export const attachmentPath = (threadId: string, id: string) =>
  `/api/threads/${encodeURIComponent(threadId)}/attachments/${encodeURIComponent(id)}`;
