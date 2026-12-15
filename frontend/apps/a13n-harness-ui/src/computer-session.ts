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
type Share = { target_id: string | null; share_epoch: number };
type SessionState = Share & {
  mode: Mode;
  yielded: boolean;
  native_overlay: boolean;
  native_requested: boolean;
  input_rate: number;
  output_rate: number;
  audio_output: boolean;
};
type Frame = Share & { jpeg: string; width: number; height: number };
type Overlay = DesktopOverlaySnapshot & { target: Share | null };
type Opening = { text: string; complete: (sent: boolean) => void };

function sameShare(a: Share | null | undefined, b: Share | null): boolean {
  return (
    !!a && !!b && a.target_id === b.target_id && a.share_epoch === b.share_epoch
  );
}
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
  private opening?: Opening;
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
  start(selection: Selection, opening?: Opening) {
    if (this.socket) return false;
    const url = new URL("/api/computer/ws", window.location.origin);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(url);
    this.socket = socket;
    this.opening = opening;
    this.display.reset();
    this.update({ ...initial, phase: "starting" });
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
          const changed = !sameShare(previous, state);
          const modeChanged = previous?.mode !== state.mode;
          const starting = this.snapshot.phase === "starting";
          if (starting) this.refresh();
          clearTimeout(this.timer);
          if (this.snapshot.phase !== "stopping") {
            this.update({
              phase: "active",
              state,
              ...(changed ? { frame: null } : {}),
              ...(changed || modeChanged ? { overlay: null } : {}),
            });
            if (starting && this.opening) {
              const opening = this.opening;
              this.opening = undefined;
              let sent = false;
              try {
                sent = this.text(opening.text);
              } finally {
                opening.complete(sent);
              }
            }
          }
          break;
        }
        case "preview": {
          const preview = message as typeof message &
            Share & { frame: Frame | null };
          const state = this.snapshot.state;
          if (
            sameShare(preview, state) &&
            (preview.frame === null || sameShare(preview.frame, state))
          )
            this.update({ frame: preview.frame });
          break;
        }
        case "overlay": {
          const overlay = (message as { snapshot?: Overlay }).snapshot;
          if (overlay && sameShare(overlay.target, this.snapshot.state))
            this.update({ overlay });
          break;
        }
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
    return true;
  }
  switch(selection: Partial<Selection>) {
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
    const opening = this.opening;
    this.opening = undefined;
    opening?.complete(false);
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
