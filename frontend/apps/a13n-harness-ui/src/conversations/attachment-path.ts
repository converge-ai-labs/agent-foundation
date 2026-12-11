export const isNewDraftId = (id: string) => /^draft_[0-9a-f]{32}$/.test(id);

export const attachmentCollectionPath = (ownerId: string) =>
  isNewDraftId(ownerId)
    ? `/api/new-drafts/${encodeURIComponent(ownerId)}/attachments`
    : `/api/threads/${encodeURIComponent(ownerId)}/attachments`;

export const attachmentPath = (ownerId: string, id: string) =>
  `${attachmentCollectionPath(ownerId)}/${encodeURIComponent(id)}`;
