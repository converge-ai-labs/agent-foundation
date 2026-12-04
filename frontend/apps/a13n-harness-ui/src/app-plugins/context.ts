import { createContext, useContext, useEffect, useEffectEvent } from "react";
import type {
  AppContext,
  HostActions,
  HostContext,
  HostEvent,
  WorkbenchTabContext,
} from "./contract";

export const BrowserAppContext = createContext<AppContext | null>(null);
export const HostViewContext = createContext<HostContext | null>(null);
export const HostActionsContext = createContext<HostActions | null>(null);
export const HostEventsContext = createContext<
  ((listener: (event: HostEvent) => void) => () => void) | null
>(null);
export const AppWorkbenchTabContext = createContext<WorkbenchTabContext | null>(
  null,
);
function required<T>(value: T | null, name: string): T {
  if (!value)
    throw new Error(`${name} requires a mounted Harness UI App surface.`);
  return value;
}
export function useApp(): AppContext {
  return required(useContext(BrowserAppContext), "useApp");
}
export function useHostContext(): HostContext {
  return required(useContext(HostViewContext), "useHostContext");
}
export function useHostEvents(listener: (event: HostEvent) => void): void {
  const subscribe = required(useContext(HostEventsContext), "useHostEvents");
  const receive = useEffectEvent(listener);
  useEffect(() => subscribe((event) => receive(event)), [subscribe]);
}
export function useHostActions(): HostActions {
  return required(useContext(HostActionsContext), "useHostActions");
}
export function useWorkbenchTab(): WorkbenchTabContext {
  return required(useContext(AppWorkbenchTabContext), "useWorkbenchTab");
}
