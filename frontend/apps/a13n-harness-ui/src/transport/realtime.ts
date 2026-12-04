import type { Schema } from "./client";
import { apiOrigin } from "../platform";
import { canConnect, pageLifecycle, type PageState } from "../page-lifecycle";

type Subscription = {
  stream: "summary" | "focus" | "browser" | "side";
  root?: string;
  cursor: () => string | undefined;
  receive: (frame: unknown) => void;
  state: (value: string) => void;
};
type Channel = Subscription & {
  id: string;
  attached: boolean;
  restartTimer?: ReturnType<typeof setTimeout>;
};

// One authenticated socket per access lifetime. Each channel owns its cursor;
// parking the socket or a wire subscription leaves its logical observer intact.
export class Realtime {
  private socket?: WebSocket;
  private readonly channels = new Set<Channel>();
  private nextId = 0;
  private timer?: ReturnType<typeof setTimeout>;
  private heartbeat?: ReturnType<typeof setTimeout>;
  private unobserve?: () => void;
  private failures = 0;
  private closed = false;
  private suspended = false;

  constructor(
    private readonly key: string,
    private readonly unauthorized: () => void,
    private readonly endpoint?: URL,
    private readonly retryUnauthorized = false,
    private readonly interrupted?: () => void,
    private readonly verified?: () => void,
  ) {}

  subscribe(subscription: Subscription) {
    const channel: Channel = {
      ...subscription,
      id: this.id(),
      attached: false,
    };
    if (!this.closed) {
      this.unobserve ??= pageLifecycle.subscribe(this.pageChanged);
      this.channels.add(channel);
      channel.state("Connecting");
      if (canConnect()) this.start(channel);
      this.connect();
    }
    const close = () => {
      if (!this.channels.delete(channel)) return;
      this.detach(channel);
      if (!this.channels.size) {
        this.disconnect();
        this.unobserve?.();
        this.unobserve = undefined;
      }
    };
    close.restart = (delay?: number) => {
      if (!this.channels.has(channel)) return;
      this.detach(channel);
      if (!canConnect() || this.suspended) return;
      if (delay === undefined) this.start(channel);
      else {
        const generation = pageLifecycle.getSnapshot().generation;
        const timer = setTimeout(() => {
          if (channel.restartTimer !== timer) return;
          channel.restartTimer = undefined;
          if (
            generation === pageLifecycle.getSnapshot().generation &&
            canConnect()
          )
            this.start(channel);
        }, delay);
        channel.restartTimer = timer;
      }
    };
    close.retry = () => {
      if (!canConnect() || this.suspended) return;
      if (channel.restartTimer !== undefined) close.restart();
      this.retry(false);
    };
    return close;
  }

  retry(replaceConnecting = true) {
    if (!canConnect() || this.suspended) return;
    if (replaceConnecting && this.socket?.readyState === WebSocket.CONNECTING)
      this.disconnect();
    clearTimeout(this.timer);
    this.timer = undefined;
    for (const channel of this.channels) {
      if (channel.restartTimer !== undefined) this.detach(channel);
      this.start(channel);
    }
    this.connect();
  }

  private id() {
    return `channel-${++this.nextId}`;
  }

  private pageChanged = (state: PageState, previous: PageState) => {
    clearTimeout(this.timer);
    this.timer = undefined;
    for (const channel of this.channels) {
      clearTimeout(channel.restartTimer);
      channel.restartTimer = undefined;
    }
    if (previous.phase === "visible" && state.phase !== "visible") {
      for (const channel of this.channels) {
        if (channel.stream !== "summary") this.detach(channel);
      }
    }
    if (
      state.phase === "quiesced" ||
      !state.online ||
      (state.phase === "grace" && this.socket?.readyState !== WebSocket.OPEN)
    ) {
      this.disconnect();
      for (const channel of this.channels) channel.state("Reconnecting");
    } else if (state.phase === "visible" && !this.suspended) {
      this.failures = 0;
      for (const channel of this.channels) this.start(channel);
      this.connect();
    }
  };

  private send(command: Omit<Schema<"RealtimeCommand">, "version">) {
    if (this.socket?.readyState === WebSocket.OPEN)
      this.socket.send(JSON.stringify({ version: 1, ...command }));
  }

  private detach(channel: Channel) {
    clearTimeout(channel.restartTimer);
    channel.restartTimer = undefined;
    if (channel.attached)
      this.send({ kind: "unsubscribe", channel: channel.id });
    channel.attached = false;
    channel.id = this.id();
  }

  private start(channel: Channel) {
    if (channel.attached || this.socket?.readyState !== WebSocket.OPEN) return;
    channel.attached = true;
    this.send({
      kind: "subscribe",
      channel: channel.id,
      stream: channel.stream,
      root_thread_id: channel.root ?? null,
      after: channel.cursor() ?? null,
    });
  }

  private connect() {
    if (
      this.closed ||
      this.suspended ||
      this.socket ||
      this.timer !== undefined ||
      !this.channels.size ||
      !canConnect()
    )
      return;
    const url = this.endpoint ?? new URL("/api/realtime/connect", apiOrigin());
    if (url.protocol === "https:") url.protocol = "wss:";
    else if (url.protocol === "http:") url.protocol = "ws:";
    const socket = new WebSocket(url);
    this.socket = socket;
    const generation = pageLifecycle.getSnapshot().generation;
    const alive = (timeout: number) => {
      clearTimeout(this.heartbeat);
      this.heartbeat = setTimeout(() => {
        if (this.socket === socket) socket.close();
      }, timeout);
    };
    alive(10_000);
    socket.onopen = () => {
      if (this.socket !== socket) return;
      if (
        !canConnect() ||
        generation !== pageLifecycle.getSnapshot().generation
      ) {
        this.disconnect();
        return;
      }
      socket.send(JSON.stringify({ api_key: this.key }));
      for (const channel of this.channels) this.start(channel);
      alive(35_000);
    };
    let authenticated = false;
    socket.onmessage = ({ data }) => {
      if (this.socket !== socket) return;
      try {
        const message = JSON.parse(String(data));
        if (message.version !== 1)
          throw new Error("Unsupported realtime version");
        alive(35_000);
        this.failures = 0;
        if (!authenticated) {
          authenticated = true;
          this.verified?.();
        }
        if (message.kind === "ping") {
          this.send({ kind: "pong" });
          return;
        }
        const channel = [...this.channels].find(
          (item) => item.attached && item.id === message.channel,
        );
        channel?.receive(message.frame);
      } catch {
        // Invalid framing cannot safely advance any channel's resume cursor.
        socket.close();
      }
    };
    socket.onclose = ({ code }) => {
      if (this.socket !== socket) return;
      this.disconnect(false);
      if (!canConnect()) return;
      // The current socket can outlive a short hidden grace period.
      if (code === 4401) {
        if (!this.retryUnauthorized) this.close();
        this.unauthorized();
        if (!this.retryUnauthorized) return;
      } else this.interrupted?.();
      for (const channel of this.channels) channel.state("Reconnecting");
      if (this.closed || !this.channels.size) return;
      const retryGeneration = pageLifecycle.getSnapshot().generation;
      const timer = setTimeout(
        () => {
          if (this.timer !== timer) return;
          this.timer = undefined;
          if (retryGeneration === pageLifecycle.getSnapshot().generation)
            this.connect();
        },
        Math.min(1000 * 2 ** this.failures++, 15000),
      );
      this.timer = timer;
    };
  }

  private disconnect(closeSocket = true) {
    clearTimeout(this.timer);
    clearTimeout(this.heartbeat);
    this.timer = undefined;
    const socket = this.socket;
    this.socket = undefined;
    for (const channel of this.channels) this.detach(channel);
    if (closeSocket) socket?.close();
  }

  suspend() {
    this.suspended = true;
    this.disconnect();
  }

  resume() {
    this.suspended = false;
    this.connect();
  }

  close() {
    this.closed = true;
    this.disconnect();
    this.channels.clear();
    this.unobserve?.();
    this.unobserve = undefined;
  }
}
