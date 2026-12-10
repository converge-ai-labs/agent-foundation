import { ChildProcess, spawn } from "node:child_process";
import { PassThrough } from "node:stream";
import { afterEach, expect, it, vi } from "vitest";
import { startApp } from "./app-fixture";

vi.mock("node:child_process", async (importOriginal) => ({
  ...(await importOriginal<typeof import("node:child_process")>()),
  spawn: vi.fn(),
}));

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function serverFixture() {
  const server = Object.assign(new ChildProcess(), {
    stdin: new PassThrough(),
    stdout: new PassThrough(),
    stderr: new PassThrough(),
  });
  vi.mocked(spawn).mockReturnValue(server);
  const exit = (code: number | null, signal: NodeJS.Signals | null = null) => {
    server.exitCode = code;
    server.signalCode = signal;
    server.emit("exit", code, signal);
  };
  const close = () => server.emit("close", server.exitCode, server.signalCode);
  const ready = () =>
    server.stdout.write(
      'A13N_WEBUI_TEST_READY {"origin":"http://fixture","native_root":"native","fixture_root":"root"}\n',
    );
  return { server, exit, close, ready };
}

it("accepts graceful App shutdown and stops only once", async () => {
  const { server, exit, close, ready } = serverFixture();
  const started = startApp();
  ready();
  const app = await started;
  const stop = vi.spyOn(server.stdin, "end");
  server.stdin.on("finish", () => {
    exit(0);
    close();
  });
  await Promise.all([app.close(), app.close()]);
  expect(stop).toHaveBeenCalledOnce();
});

it("reports an App that already exited abnormally with stderr after exit", async () => {
  const { server, exit, close, ready } = serverFixture();
  const started = startApp();
  ready();
  const app = await started;
  exit(1);
  expect(app.signal.aborted).toBe(true);
  expect(app.signal.reason).toEqual(
    expect.objectContaining({ message: expect.stringContaining("code=1") }),
  );
  const stopped = expect(app.close()).rejects.toThrow(
    /code=1, signal=null\)[\s\S]*cleanup failed/,
  );
  server.stderr.write("cleanup failed");
  close();
  await stopped;
});

it("kills a stalled startup, then reports the startup and cleanup failure with drained stderr", async () => {
  vi.useFakeTimers();
  const { server, exit, close } = serverFixture();
  const kill = vi.spyOn(server, "kill").mockImplementation(() => {
    exit(null, "SIGKILL");
    return true;
  });
  const started = expect(startApp()).rejects.toThrow(
    /startup timed out waiting for A13N_WEBUI_TEST_READY after 45000ms[\s\S]*Cleanup failed:[\s\S]*SIGKILL[\s\S]*Python stderr:\nmigration still running/,
  );
  await vi.advanceTimersByTimeAsync(57000);
  expect(kill).toHaveBeenCalledWith("SIGKILL");
  server.stderr.write("migration still running");
  close();
  await started;
  expect(vi.getTimerCount()).toBe(0);
});

it("reports a missing Python executable", async () => {
  const { server } = serverFixture();
  const started = expect(startApp()).rejects.toThrow(
    /Could not start Test App with .*ENOENT/,
  );
  server.emit("error", new Error("spawn ENOENT"));
  server.emit("close", -2, null);
  await started;
});

it("reports invalid readiness JSON without letting the line handler crash", async () => {
  const { server, exit, close } = serverFixture();
  server.stdin.on("finish", () => {
    server.stdin.emit(
      "error",
      Object.assign(new Error("closed pipe"), { code: "EPIPE" }),
    );
    exit(0);
    close();
  });
  const started = expect(startApp()).rejects.toThrow(
    "Invalid Test App readiness JSON",
  );
  server.stdout.write(
    '{"origin":"http://unrelated","native_root":"other","fixture_root":"wrong"}\n',
  );
  server.stdout.write("A13N_WEBUI_TEST_READY {broken}\n");
  await started;
});
