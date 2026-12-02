import { createContext, useContext, useEffect } from "react";

import type { ComposerReference } from "./composer-reference";
export type { ComposerReference } from "./composer-reference";

/** Resource actions start a draft. The workspace shortcut resumes the open conversation. */
export const ComposerPanelContext = createContext<{
  launch: (
    agentId: string,
    reference?: ComposerReference,
    message?: string,
  ) => void;
  setPageReference: (value: ComposerReference | undefined) => void;
  setFullPage: (active: boolean) => void;
  show: () => void;
  open: boolean;
  available: boolean;
  pending: boolean;
} | null>(null);

/** The mounted resource view owns the selection, including filters outside the URL. */
export function useComposerPageReference(reference?: ComposerReference) {
  const setReference = useContext(ComposerPanelContext)?.setPageReference;
  const serialized = JSON.stringify(reference);
  useEffect(() => {
    if (!setReference || !serialized) return;
    setReference(JSON.parse(serialized) as ComposerReference);
    return () => setReference(undefined);
  }, [setReference, serialized]);
}

export function useFullPageComposer(active: boolean) {
  const setFullPage = useContext(ComposerPanelContext)?.setFullPage;
  useEffect(() => {
    if (!active || !setFullPage) return;
    setFullPage(true);
    return () => setFullPage(false);
  }, [active, setFullPage]);
}
