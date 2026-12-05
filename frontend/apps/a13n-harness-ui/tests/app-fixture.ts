import { spawn } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

const startupTimeout = 45000;
export const appHookTimeout = 65000;
const readyPrefix = "A13N_WEBUI_TEST_READY ";
const shutdownTimeout = 12000;
const killTimeout = 2000;
const script = fileURLToPath(new URL("./protocol_server.py", import.meta.url));
const workspacePython = fileURLToPath(
  new URL(
    process.platform === "win32"
      ? "../../../../.venv/Scripts/python.exe"
      : "../../../../.venv/bin/python",
    import.meta.url,
  ),
);

interface Address {
  origin: string;
  native_root: string;
  fixture_root: string;
}

async function within<T>(pending: Promise<T>, ms: number) {
  let cancel = () => {};
  try {
    return await Promise.race([
      pending,
      new Promise<undefined>((resolve) => {
        const timer = setTimeout(() => resolve(undefined), ms);
        cancel = () => clearTimeout(timer);
      }),
    ]);
  } finally {
    cancel();
  }
}

/** Each suite owns an isolated App; returned paths are synthetic test data. */
export async function startApp(...args: string[]) {
  const python = process.env.A13N_WEBUI_TEST_PYTHON;
  const server = spawn(
    python ? resolve(python) : workspacePython,
    [script, ...args],
    {
      stdio: ["pipe", "pipe", "pipe"],
    },
  );
  let stderr = "";
  let processError: Error | undefined;
  let inputError: Error | undefined;
  server.stderr.setEncoding("utf8").on("data", (chunk: string) => {
    stderr += chunk;
  });
  server.on("error", (error) => {
    processError = error;
  });
  server.stdin.on("error", (error: NodeJS.ErrnoException) => {
    // The child can exit between our liveness check and the stop write.
    if (error.code !== "EPIPE") inputError = error;
  });
  const lifetime = new AbortController();
  let requestedStop = false;
  let earlyExit: Error | undefined;
  server.once("exit", (code, signal) => {
    if (requestedStop) return;
    earlyExit = new Error(
      `Test App exited after spawn (code=${code}, signal=${signal})`,
    );
    lifetime.abort(earlyExit);
  });
  let didClose = false;
  const closed = new Promise<{ code: number | null; signal: string | null }>(
    (resolve) => {
      server.once("close", (code, signal) => {
        didClose = true;
        resolve({ code, signal });
      });
    },
  );
  const lines = createInterface({ input: server.stdout });
  const stop = async () => {
    requestedStop = true;
    lifetime.abort();
    if (!didClose && server.exitCode === null && server.signalCode === null)
      server.stdin.end("stop\n");
    const graceful = await within(closed, shutdownTimeout);
    if (graceful) return graceful;
    server.kill("SIGKILL");
    const killed = await within(closed, killTimeout);
    if (!killed) throw new Error("App process did not close after SIGKILL");
    throw new Error(`App shutdown timed out (signal=${killed.signal})`);
  };
  let stopping: ReturnType<typeof stop> | undefined;
  const stopOnce = () => (stopping ??= stop());
  let onLine: ((line: string) => void) | undefined;
  const ready = new Promise<Address>((resolve, reject) => {
    onLine = (line) => {
      if (!line.startsWith(readyPrefix)) return;
      try {
        const address = JSON.parse(
          line.slice(readyPrefix.length),
        ) as Partial<Address>;
        if (
          typeof address.origin !== "string" ||
          typeof address.native_root !== "string" ||
          typeof address.fixture_root !== "string"
        )
          throw new Error("Missing origin or fixture paths");
        resolve(address as Address);
      } catch (cause) {
        reject(new Error("Invalid Test App readiness JSON", { cause }));
      }
    };
    lines.on("line", onLine);
  });
  try {
    const address = await within(
      Promise.race([
        ready,
        closed.then(({ code, signal }) => {
          throw new Error(
            processError
              ? `Could not start Test App with ${python ?? workspacePython}: ${processError.message}`
              : `Test App exited before readiness (code=${code}, signal=${signal})`,
          );
        }),
      ]),
      startupTimeout,
    );
    if (!address) throw new Error("Test App startup timed out");
    lifetime.signal.throwIfAborted();
    return {
      ...address,
      signal: lifetime.signal,
      close: async () => {
        try {
          const { code, signal } = await stopOnce();
          if (code !== 0)
            throw new Error(`App exited (code=${code}, signal=${signal})`);
          if (earlyExit) throw earlyExit;
          if (inputError) throw inputError;
        } catch (cause) {
          throw new Error(`Test App shutdown failed: ${cause}\n${stderr}`, {
            cause,
          });
        }
      },
    };
  } catch (cause) {
    let cleanup = "";
    try {
      await stopOnce();
      if (inputError) throw inputError;
    } catch (error) {
      cleanup = `\nCleanup failed: ${error}`;
    }
    throw new Error(`${cause}${cleanup}\n${stderr}`, { cause });
  } finally {
    if (onLine) lines.off("line", onLine);
    lines.close();
    server.stdout.resume();
  }
}

/** Reuse the protocol project's shared App when available, else start one. */
export async function sharedOrStartApp(...args: string[]) {
  const readyFile = process.env.A13N_WEBUI_PROTOCOL_READY_FILE;
  if (
    readyFile &&
    (args.length === 0 || (args.length === 1 && args[0] === "--native"))
  ) {
    const deadline = Date.now() + startupTimeout;
    while (!existsSync(readyFile)) {
      if (Date.now() > deadline) {
        throw new Error("Shared Test App startup timed out");
      }
      await new Promise((resolve) => setTimeout(resolve, 2));
    }
    const payload = JSON.parse(readFileSync(readyFile, "utf8")) as Partial<
      Address & { error: string }
    >;
    if (payload.error) throw new Error(payload.error);
    const lifetime = new AbortController();
    return {
      origin: payload.origin!,
      native_root: payload.native_root!,
      fixture_root: payload.fixture_root!,
      signal: lifetime.signal,
      close: async () => {
        lifetime.abort();
      },
    };
  }
  return startApp(...args);
}

/** Observe already-received client state; never retry requests or submissions. */
export function waitForState(signal: AbortSignal, predicate: () => boolean) {
  signal.throwIfAborted();
  if (predicate()) return Promise.resolve();
  return new Promise<void>((resolve, reject) => {
    const stop = () => {
      clearInterval(check);
      clearTimeout(timeout);
      signal.removeEventListener("abort", aborted);
    };
    const aborted = () => {
      stop();
      reject(signal.reason);
    };
    const check = setInterval(() => {
      try {
        if (predicate()) {
          stop();
          resolve();
        }
      } catch (error) {
        stop();
        reject(error);
      }
    }, 2);
    const timeout = setTimeout(() => {
      stop();
      reject(new Error(`Client state did not arrive: ${predicate}`));
    }, 10000);
    signal.addEventListener("abort", aborted, { once: true });
  });
}
