// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, waitFor } from "@testing-library/react";
import { retainedImage } from "./attachment-thumbnail";
import type { Schema, Transport } from "../transport/client";

const attachment: Schema<"ThreadAttachment"> = {
  attachment_id: "attachment-image",
  name: "photo.png",
  media_type: "image/png",
  size: 3,
};
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function urls() {
  const createObjectURL = vi.fn().mockReturnValue("blob:retained-image");
  const revokeObjectURL = vi.fn();
  vi.stubGlobal(
    "URL",
    class extends URL {
      static createObjectURL = createObjectURL;
      static revokeObjectURL = revokeObjectURL;
    },
  );
  return { createObjectURL, revokeObjectURL };
}
it("loads retained image bytes through transport and revokes its URL on disposal", async () => {
  const url = urls();
  const fetch = vi
    .fn()
    .mockResolvedValue(
      new Response("png", { headers: { "Content-Type": "image/png" } }),
    );
  const image = document.createElement("img");
  const dispose = retainedImage(
    image,
    { fetch } as unknown as Transport,
    "thread one",
    attachment,
  );
  expect(fetch.mock.calls[0][0]).toBe(
    "/api/threads/thread%20one/attachments/attachment-image",
  );
  await waitFor(() => expect(image.src).toBe("blob:retained-image"));
  fireEvent.load(image);
  expect(image.hidden).toBe(false);
  fireEvent.error(image);
  expect(image.hidden).toBe(true);
  dispose();
  expect(url.revokeObjectURL).toHaveBeenCalledWith("blob:retained-image");
});
it("does not create a late object URL after cancellation or fetch non-image attachments", async () => {
  const url = urls();
  let resolve!: (response: Response) => void;
  const pending = new Promise<Response>((done) => {
    resolve = done;
  });
  const fetch = vi.fn().mockReturnValue(pending);
  const image = document.createElement("img");
  const dispose = retainedImage(
    image,
    { fetch } as unknown as Transport,
    "one",
    attachment,
  );
  dispose();
  const response = new Response("late");
  const readBody = vi.spyOn(response, "blob");
  resolve(response);
  await pending;
  expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
  expect(readBody).not.toHaveBeenCalled();
  expect(url.createObjectURL).not.toHaveBeenCalled();
  const noImage = retainedImage(
    image,
    { fetch } as unknown as Transport,
    "one",
    { ...attachment, media_type: "text/plain" },
  );
  expect(fetch).toHaveBeenCalledTimes(1);
  noImage();
});
