import {
  ApiError,
  createClient,
  ProtocolError,
  type Client,
} from "../service-client";
import { isSessionCsrfError } from "../service-client/errors";
import type { SessionInvalidation } from "../service-client/transport";
import {
  QueryCache,
  QueryClient,
  QueryClientProvider,
  useQuery,
} from "@tanstack/react-query";
import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import {
  data,
  isUnauthorized,
  representation,
  type Schema,
} from "../shared/api";

export interface IdentityData {
  user: ReturnType<typeof representation<Schema["Profile"]>>;
  organizations: Schema["Organization"][];
  sessionVersion: number;
}

class ExplicitSignOut extends ApiError {
  constructor() {
    super(401, "unauthenticated", "Authentication is required", {}, null);
  }
}

let sessionVersion = 0;

const ClientContext = createContext<Client | null>(null);
const AuthContext = createContext<ReturnType<typeof useIdentity> | null>(null);
const identityKey = ["identity"] as const;
const identityQuery = { queryKey: identityKey, exact: true };
const sessionQueries = {
  predicate: (query: { queryKey: readonly unknown[] }) =>
    query.queryKey[0] !== identityKey[0],
};
const replayedUnauthorizedQueries = new WeakSet<object>();
const queryClient = new QueryClient({
  queryCache: new QueryCache({
    onSuccess: (_, query) => {
      replayedUnauthorizedQueries.delete(query);
    },
    onError: (error, query) => {
      if (query.queryKey[0] === identityKey[0] && isUnauthorized(error)) {
        // React Query retains successful data when a background fetch fails.
        query.setState({ data: undefined, dataUpdatedAt: 0 });
        clearSessionData();
      }
    },
  }),
  defaultOptions: {
    queries: { retry: false, staleTime: 15_000 },
    mutations: { retry: false },
  },
});

function clearSessionData() {
  void queryClient.cancelQueries(sessionQueries);
  queryClient.removeQueries(sessionQueries);
  queryClient.getMutationCache().clear();
}

let identityRevalidation:
  { promise: Promise<void>; sawUnauthorized: boolean } | undefined;
function recheckIdentity(reason: SessionInvalidation): Promise<void> {
  if (identityRevalidation) {
    if (reason === "unauthorized") identityRevalidation.sawUnauthorized = true;
    return identityRevalidation.promise;
  }
  // Cancel any ordinary fetch, even an initial one without cached data.
  const revalidation = {
    sawUnauthorized: false,
    promise: queryClient.cancelQueries(identityQuery).then(async () => {
      try {
        while (identityRevalidation === revalidation) {
          revalidation.sawUnauthorized = false;
          await queryClient.invalidateQueries(identityQuery);
          // A newer 401 can arrive while a pre-revocation 200 is in flight.
          if (
            !revalidation.sawUnauthorized ||
            isUnauthorized(queryClient.getQueryState(identityKey)?.error)
          )
            break;
        }
        if (
          identityRevalidation !== revalidation ||
          queryClient.getQueryState(identityKey)?.status !== "success"
        )
          return;
        // Retry a stale 401 once per failure streak. Do not make later identity
        // checks wait for these resource requests, which can fail independently.
        const unauthorized = queryClient.getQueryCache().findAll({
          type: "active",
          predicate: (query) =>
            sessionQueries.predicate(query) &&
            isUnauthorized(query.state.error) &&
            !replayedUnauthorizedQueries.has(query),
        });
        for (const query of unauthorized)
          replayedUnauthorizedQueries.add(query);
        if (unauthorized.length)
          void queryClient.invalidateQueries(
            {
              type: "active",
              predicate: (query) => unauthorized.includes(query),
            },
            { cancelRefetch: false },
          );
      } finally {
        if (identityRevalidation === revalidation)
          identityRevalidation = undefined;
      }
    }),
  };
  identityRevalidation = revalidation;
  return revalidation.promise;
}

function onSessionInvalidated(reason: SessionInvalidation) {
  if (!isUnauthorized(queryClient.getQueryState(identityKey)?.error))
    void recheckIdentity(reason);
}

export function revalidateSession(error: unknown) {
  if (isUnauthorized(error)) onSessionInvalidated("unauthorized");
}

async function readIdentity(client: Client, signal: AbortSignal) {
  const probes = new AbortController();
  const probeSignal = AbortSignal.any([signal, probes.signal]);
  let rejectUnauthorized!: (error: unknown) => void;
  const unauthorized = new Promise<never>((_, reject) => {
    rejectUnauthorized = reject;
  });
  const checked = <T,>(request: Promise<T>) =>
    request.catch((error: unknown) => {
      if (isUnauthorized(error)) rejectUnauthorized(error);
      throw error;
    });
  try {
    // A non-401 failure waits for the other reads, but a 401 is decisive immediately.
    const [user, session, organizations] = await Promise.race([
      unauthorized,
      Promise.allSettled([
        checked(
          client.session
            .GET("/api/v1/users/me", { signal: probeSignal })
            .then(representation),
        ),
        checked(
          client.session
            .GET("/api/v1/auth/session", { signal: probeSignal })
            .then(data),
        ),
        checked(
          client.session
            .GET("/api/v1/organizations", { signal: probeSignal })
            .then(data),
        ),
      ]),
    ]);
    if (user.status === "rejected") throw user.reason;
    if (session.status === "rejected") throw session.reason;
    if (organizations.status === "rejected") throw organizations.reason;
    return {
      user: user.value,
      session: session.value,
      organizations: organizations.value.items,
    };
  } finally {
    probes.abort();
  }
}

function useIdentity(client: Client, renew: () => void) {
  const query = useQuery<IdentityData>({
    queryKey: identityKey,
    queryFn: async ({ signal }) => {
      let restored: Awaited<ReturnType<typeof readIdentity>>;
      try {
        restored = await readIdentity(client, signal);
        // Separate reads can see different cookies during a cross-tab sign-in.
        if (restored.user.value.id !== restored.session.user.id)
          restored = await readIdentity(client, signal);
        if (restored.user.value.id !== restored.session.user.id)
          throw new ProtocolError("Your browser session changed. Try again.");
      } catch (error) {
        signal.throwIfAborted();
        if (isUnauthorized(error)) {
          client.setCsrfToken(undefined);
          client.abortSessionRequests();
        }
        throw error;
      }
      signal.throwIfAborted();
      const { user, session, organizations } = restored;
      const previous = queryClient.getQueryData<IdentityData>(identityKey);
      const tokenChanged = client.setCsrfToken(session.csrf_token);
      const changed =
        previous && (tokenChanged || previous.user.value.id !== user.value.id);
      if (changed) {
        client.abortSessionRequests();
        clearSessionData();
      }
      return {
        user,
        organizations,
        sessionVersion:
          !previous || changed ? ++sessionVersion : previous.sessionVersion,
      };
    },
  });
  const anonymous = isUnauthorized(query.error);
  const forgetSession = () => {
    identityRevalidation = undefined;
    void queryClient.cancelQueries(identityQuery);
    // Mark the existing query anonymous without scheduling a fetch on the old client.
    queryClient.getQueryCache().find(identityQuery)?.setState({
      data: undefined,
      dataUpdatedAt: 0,
      error: new ExplicitSignOut(),
      status: "error",
    });
    client.close();
    clearSessionData();
    renew();
  };
  return {
    ...query,
    data: anonymous ? undefined : query.data,
    anonymous,
    explicitlySignedOut: query.error instanceof ExplicitSignOut,
    refresh: () =>
      identityRevalidation?.promise ??
      queryClient.invalidateQueries(identityQuery),
    authenticated: (csrf: string) => {
      identityRevalidation = undefined;
      client.setCsrfToken(csrf);
      client.abortSessionRequests();
      clearSessionData();
      void queryClient.resetQueries(identityQuery);
    },
    forgetSession,
    logout: async (onEnded?: (logoutUrl?: string) => void) => {
      const userId = query.data?.user.value.id;
      const end = async () => {
        try {
          return (await client.session.POST("/api/v1/auth/logout")).data
            ?.logout_url;
        } catch (error) {
          if (!isUnauthorized(error)) throw error;
          return undefined;
        }
      };
      const currentUserId = () =>
        queryClient.getQueryData<IdentityData>(identityKey)?.user.value.id;
      if (currentUserId() && currentUserId() !== userId)
        throw new ProtocolError("Your browser session changed. Try again.");
      let logoutUrl: string | undefined;
      try {
        logoutUrl = await end();
      } catch (error) {
        if (!isSessionCsrfError(error)) throw error;
        await recheckIdentity("csrf");
        const identity = queryClient.getQueryState<IdentityData>(identityKey);
        if (!isUnauthorized(identity?.error)) {
          if (identity?.error) throw identity.error;
          // An explicit sign-out may retry for the same account, not a replacement account.
          if (identity?.data?.user.value.id !== userId) throw error;
          logoutUrl = await end();
        }
      }
      if (currentUserId() && currentUserId() !== userId)
        throw new ProtocolError("Your browser session changed. Try again.");
      try {
        // Explicit sign-out owns navigation before the anonymous route guard can act.
        onEnded?.(logoutUrl);
      } finally {
        forgetSession();
      }
      return logoutUrl;
    },
  };
}
function Identity({
  children,
  renew,
}: {
  children: ReactNode;
  renew: () => void;
}) {
  const identity = useIdentity(useClient(), renew);
  return (
    <AuthContext.Provider value={identity}>{children}</AuthContext.Provider>
  );
}
function sessionClient() {
  return createClient({
    baseUrl: window.location.origin,
    auth: { type: "session" },
    onSessionInvalidated,
  });
}
export function AuthProvider({ children }: { children: ReactNode }) {
  const [client, setClient] = useState(sessionClient);
  useEffect(() => () => client.close(), [client]);
  return (
    <QueryClientProvider client={queryClient}>
      <ClientContext.Provider value={client}>
        <Identity renew={() => setClient(sessionClient())}>{children}</Identity>
      </ClientContext.Provider>
    </QueryClientProvider>
  );
}
export function useClient() {
  const client = useContext(ClientContext);
  if (!client) throw new Error("Missing client provider");
  return client;
}
export function useAuth() {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error("Missing identity provider");
  return auth;
}
