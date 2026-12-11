import { createContext } from "react";
import type { ThreadDraft } from "./draft";
import { NewDraftStore } from "./new-draft";

export const ComposerDrafts = createContext(new Map<string, ThreadDraft>());
export const NewConversationDrafts = createContext(new NewDraftStore());
