import type { DesktopOverlaySnapshot } from "a13n-ui";
import { isDisplayItem } from "a13n-ui/display";
import { FocusDisplay, type DisplayBlock } from "./conversations/stream";
import processor from "./conversations/dictation-worklet.js?url&no-inline";

export type Mode = "guide" | "control";
export type Selection = {
  target_id: string;
  mode: Mode;
  native_overlay: boolean;
};
type SessionState = {
  mode: Mode;
  target_id: string | null;
  yielded: boolean;
  native_overlay: boolean;
  native_requested: boolean;
  input_rate: number;
  output_rate: number;
  audio_output: boolean;
};
type Frame = { jpeg: string; width: number; height: number; target_id: string };
type Overlay = DesktopOverlaySnapshot & { target_id?: string | null };
type Snapshot = {
  phase: "idle" | "starting" | "active" | "stopping";
  state: SessionState | null;
  frame: Frame | null;
  overlay: Overlay | null;
  blocks: DisplayBlock[];
  mic: boolean;
  speaker: boolean;
  error: { message: string; code?: string } | null;
};
const initial: Snapshot = {
  phase: "idle",
  state: null,
  frame: null,
  overlay: null,
  blocks: [],
  mic: false,
  speaker: false,
  error: null,
};

export class ComputerSession {
  private snapshot = initial;
  private listeners = new Set<() => void>();
  private socket?: WebSocket;
  private timer?: ReturnType<typeof setTimeout>;
  private display = new FocusDisplay();
  private mic?: AbortController;
  private speaker?: AudioContext;
  private audioSources = new Set<AudioBufferSourceNode>();
  private nextAudio = 0;
  constructor(
    private key: string | null,
    private refresh: () => void,
  ) {}
  getSnapshot = () => this.snapshot;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };
  private update(patch: Partial<Snapshot>) {
    this.snapshot = { ...this.snapshot, ...patch };
    for (const listener of this.listeners) listener();
  }
  private send(value: Record<string, unknown>) {
    if (this.socket?.readyState !== WebSocket.OPEN) return false;
    this.socket.send(JSON.stringify(value));
    return true;
  }
  start(selection: Selection) {
    if (this.socket) return;
    this.display.reset();
    this.update({ ...initial, phase: "starting" });
    const url = new URL("/api/computer/ws", window.location.origin);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(url);
    this.socket = socket;
    socket.binaryType = "arraybuffer";
    socket.onopen = () => {
      if (this.socket !== socket) return;
      this.send({ api_key: this.key });
      this.send({ type: "start", ...selection });
    };
    socket.onmessage = (event) => {
      if (this.socket !== socket) return;
      if (event.data instanceof ArrayBuffer) {
        this.play(event.data);
        return;
      }
      const message = JSON.parse(event.data) as { type: string };
      switch (message.type) {
        case "state": {
          const state = message as typeof message & SessionState;
          const previous = this.snapshot.state;
          const changed = previous?.target_id !== state.target_id;
          const modeChanged = previous?.mode !== state.mode;
          if (this.snapshot.phase === "starting") this.refresh();
          clearTimeout(this.timer);
          if (this.snapshot.phase !== "stopping") {
            this.update({
              phase: "active",
              state,
              ...(changed ? { frame: null } : {}),
              ...(changed || modeChanged ? { overlay: null } : {}),
            });
          }
          break;
        }
        case "preview":
          this.update({ frame: (message as { frame?: Frame }).frame ?? null });
          break;
        case "overlay":
          this.update({
            overlay: (message as { snapshot?: Overlay }).snapshot ?? null,
          });
          break;
        case "interrupted":
          this.clearPlayback();
          break;
        case "checkpoint":
          this.refresh();
          break;
        case "display": {
          const { items, reset } = message as typeof message & {
            items: unknown[];
            reset: boolean;
          };
          if (reset) this.display.reset();
          this.update({
            blocks: this.display.applyDisplayItems(items.filter(isDisplayItem)),
          });
          break;
        }
        case "stopped":
          this.release();
          break;
        case "failed":
        case "error": {
          const { code, message: detail } = message as {
            code?: string;
            message?: string;
          };
          this.update({
            error: { code, message: detail ?? "Live Computer disconnected." },
          });
          if (message.type === "failed") this.release();
          break;
        }
      }
    };
    socket.onclose = (event) => {
      if (this.socket !== socket) return;
      if (!this.snapshot.error && this.snapshot.phase !== "stopping") {
        this.update({
          error: {
            message: "Live Computer disconnected.",
            code: event.code === 4401 ? "unauthorized" : undefined,
          },
        });
      }
      this.release();
    };
    this.timer = setTimeout(() => {
      this.update({
        error: { message: "Live Computer connection timed out." },
      });
      this.release();
    }, 60_000);
  }
  switch(selection: Selection) {
    this.send({ type: "switch", ...selection });
  }
  text(text: string) {
    return (
      this.snapshot.phase === "active" && this.send({ type: "text", text })
    );
  }
  yield() {
    this.send({ type: "yield" });
  }
  interrupt() {
    this.clearPlayback();
    this.send({ type: "interrupt" });
  }
  stop() {
    this.stopMic();
    this.stopSpeaker();
    if (!this.send({ type: "stop" })) return this.release();
    this.update({ phase: "stopping" });
    clearTimeout(this.timer);
    this.timer = setTimeout(this.release, 5000);
  }
  release = () => {
    const socket = this.socket;
    this.socket = undefined;
    socket?.close();
    clearTimeout(this.timer);
    this.stopMic();
    this.stopSpeaker();
    this.update({ phase: "idle", state: null, frame: null, overlay: null });
    if (socket) this.refresh();
  };
  stopMic() {
    this.mic?.abort();
    this.mic = undefined;
    this.update({ mic: false });
  }
  async startMic(deviceId: string) {
    const state = this.snapshot.state;
    if (!state || this.snapshot.phase !== "active") return;
    this.stopMic();
    const controller = new AbortController();
    this.mic = controller;
    const signal = controller.signal;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          ...(deviceId ? { deviceId: { exact: deviceId } } : {}),
        },
      });
      const stop = () => stream.getTracks().forEach((track) => track.stop());
      if (signal.aborted) stop();
      signal.throwIfAborted();
      signal.addEventListener("abort", stop, { once: true });
      const context = new AudioContext({ sampleRate: state.input_rate });
      signal.addEventListener(
        "abort",
        () => {
          void context.close();
        },
        { once: true },
      );
      await Promise.all([
        context.resume(),
        context.audioWorklet.addModule(processor),
      ]);
      signal.throwIfAborted();
      const source = context.createMediaStreamSource(stream);
      const node = new AudioWorkletNode(context, "dictation-pcm");
      source.connect(node).connect(context.destination);
      node.port.onmessage = ({ data }: MessageEvent<ArrayBuffer>) => {
        if (
          !signal.aborted &&
          this.socket?.readyState === WebSocket.OPEN &&
          this.socket.bufferedAmount < 128 * 1024
        )
          this.socket.send(data);
      };
      for (const track of stream.getAudioTracks())
        track.onended = () => {
          if (this.mic === controller) this.stopMic();
        };
      this.update({ mic: true, error: null });
    } catch {
      if (this.mic !== controller) return;
      this.stopMic();
      this.update({ error: { message: "Microphone access is unavailable." } });
    }
  }
  async startSpeaker() {
    if (this.speaker || !this.snapshot.state?.audio_output) return;
    try {
      const context = new AudioContext();
      this.speaker = context;
      await context.resume();
      if (this.speaker === context) this.update({ speaker: true, error: null });
    } catch {
      this.stopSpeaker();
      this.update({ error: { message: "Speaker playback is unavailable." } });
    }
  }
  private clearPlayback() {
    for (const source of this.audioSources) source.stop();
    this.audioSources.clear();
    this.nextAudio = 0;
  }
  stopSpeaker() {
    this.clearPlayback();
    if (this.speaker) void this.speaker.close();
    this.speaker = undefined;
    this.update({ speaker: false });
  }
  private play(data: ArrayBuffer) {
    const context = this.speaker;
    const rate = this.snapshot.state?.output_rate;
    if (
      !context ||
      !this.snapshot.speaker ||
      !rate ||
      !data.byteLength ||
      data.byteLength % 2
    )
      return;
    if (this.nextAudio - context.currentTime > 3) return;
    const pcm = new DataView(data);
    const buffer = context.createBuffer(1, pcm.byteLength / 2, rate);
    const samples = buffer.getChannelData(0);
    for (let index = 0; index < samples.length; index++)
      samples[index] = pcm.getInt16(index * 2, true) / 32768;
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(context.destination);
    const start = Math.max(context.currentTime, this.nextAudio);
    source.start(start);
    this.nextAudio = start + buffer.duration;
    this.audioSources.add(source);
    source.onended = () => this.audioSources.delete(source);
  }
}
