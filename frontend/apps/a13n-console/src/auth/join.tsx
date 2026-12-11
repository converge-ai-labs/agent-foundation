import { Button, FormField, Input } from "a13n-ui";
import { useQueryClient } from "@tanstack/react-query";
import { useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { useLocation, useNavigate, useParams } from "react-router";

import { ApiError } from "../service-client";
import { data } from "../shared/api";
import { ErrorNotice, Loading } from "../shared/feedback";
import { useAuthConfiguration } from "./configuration";
import { useAuth, useClient } from "./context";
import { AuthBrand, AuthNotice } from "./pages";
import styles from "./pages.module.css";

export function JoinPage() {
  const { inviteLinkId = "" } = useParams();
  return <Join key={inviteLinkId} id={inviteLinkId} />;
}

function Join({ id }: { id: string }) {
  const { t } = useTranslation();
  const { hash } = useLocation();
  const navigate = useNavigate();
  const auth = useAuth();
  const client = useClient();
  const cache = useQueryClient();
  const configuration = useAuthConfiguration();
  const token = new URLSearchParams(hash.slice(1)).get("token");
  const [signIn, setSignIn] = useState(false);
  const [existingAccount, setExistingAccount] = useState(false);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const activeInvite = useRef<AbortSignal | null>(null);

  // Cancel at commit so a late login cannot redeem for a page we just left.
  useLayoutEffect(() => {
    const controller = new AbortController();
    activeInvite.current = controller.signal;
    setPending(false);
    setError(null);
    return () => controller.abort();
  }, [id, token]);

  // Keep credentials in this page's lifetime, outside the global mutation cache.
  async function submit(event: FormEvent) {
    event.preventDefault();
    const signal = activeInvite.current;
    if (!token || pending || !signal || signal.aborted) return;
    setPending(true);
    setError(null);
    setPassword("");
    const params = { path: { link_id: id } };
    try {
      if (auth.anonymous && !signIn) {
        const result = data(
          await client.http.POST("/api/v1/invite-links/{link_id}/register", {
            params,
            signal,
            body: {
              token,
              email: email.trim(),
              password,
              ...(name.trim() ? { name: name.trim() } : {}),
            },
          }),
        );
        if (signal.aborted) return;
        auth.authenticated(result.csrf_token);
        navigate("/", { replace: true });
        return;
      }
      if (auth.anonymous) {
        const result = data(
          await client.http.POST("/api/v1/auth/login", {
            signal,
            body: { email: email.trim(), password },
          }),
        );
        if (signal.aborted) return;
        auth.authenticated(result.csrf_token);
      }
      const joined = data(
        await client.http.POST("/api/v1/invite-links/{link_id}/redeem", {
          params,
          signal,
          body: { token },
        }),
      );
      if (signal.aborted) return;
      await Promise.all([
        auth.refresh(),
        cache.invalidateQueries({ queryKey: ["workspaces"] }),
      ]);
      if (signal.aborted) return;
      navigate(
        joined.workspace_id ? `/workspace/${joined.workspace_id}` : "/",
        { replace: true },
      );
    } catch (failure) {
      if (signal.aborted) return;
      if (
        failure instanceof ApiError &&
        failure.details.reason === "email_registered"
      ) {
        setExistingAccount(true);
        setSignIn(true);
      } else {
        setError(failure);
      }
    } finally {
      if (!signal.aborted) setPending(false);
    }
  }

  const canUsePassword = configuration.data?.password_enabled === true;
  const showSso =
    auth.anonymous &&
    configuration.data &&
    (!canUsePassword || configuration.data.oidc_providers.length > 0);
  const reason = error instanceof ApiError ? error.details.reason : undefined;
  const notice =
    error instanceof ApiError && error.status === 404
      ? t("This invite link is invalid or no longer available.")
      : reason === "revoked"
        ? t("This invite link was revoked.")
        : reason === "expired"
          ? t("This invite link has expired.")
          : reason === "inviter_lost_authority"
            ? t(
                "The person who created this link can no longer invite members.",
              )
            : error instanceof ApiError &&
                error.status === 401 &&
                auth.anonymous &&
                signIn
              ? t("The email or password is incorrect.")
              : undefined;
  const submitLabel = !auth.anonymous
    ? t("Join")
    : signIn
      ? t("Sign in and join")
      : t("Create account and join");

  return (
    <main className={styles.screen} id="main-content">
      <div className={styles.column}>
        <AuthBrand />
        <h1 className={styles.title}>{t("Join with an invite link")}</h1>
        {!token ? (
          <AuthNotice>
            {t(
              "This invite link is incomplete. Open the full link you were given.",
            )}
          </AuthNotice>
        ) : auth.isPending || (auth.anonymous && configuration.isPending) ? (
          <Loading />
        ) : !auth.anonymous && !auth.data ? (
          <div className={styles.form}>
            <ErrorNotice error={auth.error} />
            <Button variant="outline" onClick={() => void auth.refresh()}>
              {t("Refresh sign-in")}
            </Button>
          </div>
        ) : auth.anonymous && !configuration.data ? (
          <div className={styles.form}>
            <ErrorNotice error={configuration.error} />
            <Button
              variant="outline"
              onClick={() => void configuration.refetch()}
            >
              {t("Try again")}
            </Button>
          </div>
        ) : (
          <>
            {(!auth.anonymous || canUsePassword) && (
              <form className={styles.form} onSubmit={submit}>
                {!auth.anonymous ? (
                  <p className={styles.description}>
                    {t("Join using your signed-in account, {{name}}.", {
                      name: auth.data?.user.value.name,
                    })}
                  </p>
                ) : (
                  <>
                    {existingAccount && (
                      <AuthNotice tone="info">
                        {t(
                          "This email already has an account. Sign in to use the invite link.",
                        )}
                      </AuthNotice>
                    )}
                    {!signIn && (
                      <FormField label={t("Your name (optional)")}>
                        <Input
                          size="lg"
                          autoComplete="name"
                          maxLength={128}
                          value={name}
                          onChange={(event) => setName(event.target.value)}
                        />
                      </FormField>
                    )}
                    <FormField label={t("Email address")}>
                      <Input
                        size="lg"
                        type="email"
                        required
                        autoComplete="username"
                        value={email}
                        onChange={(event) => setEmail(event.target.value)}
                      />
                    </FormField>
                    <FormField label={t("Password")}>
                      <Input
                        size="lg"
                        type="password"
                        required
                        minLength={signIn ? 1 : 8}
                        maxLength={1024}
                        autoComplete={
                          signIn ? "current-password" : "new-password"
                        }
                        value={password}
                        onChange={(event) => setPassword(event.target.value)}
                      />
                    </FormField>
                  </>
                )}
                {notice ? (
                  <AuthNotice>{notice}</AuthNotice>
                ) : (
                  <ErrorNotice error={error} />
                )}
                <Button
                  className={styles.submit}
                  type="submit"
                  size="lg"
                  loading={pending}
                >
                  {submitLabel}
                </Button>
              </form>
            )}
            {auth.anonymous && canUsePassword && (
              <div className={styles.links}>
                <Button
                  variant="link"
                  disabled={pending}
                  onClick={() => {
                    setError(null);
                    setExistingAccount(false);
                    setPassword("");
                    setSignIn(!signIn);
                  }}
                >
                  {signIn
                    ? t("Create a new account instead")
                    : t("Already have an account? Sign in to join")}
                </Button>
              </div>
            )}
            {showSso && (
              <div className={styles.form}>
                <AuthNotice tone="info">
                  {t(
                    "Using single sign-on? Sign in in another tab, then return here and refresh sign-in to join.",
                  )}
                </AuthNotice>
                <div className={styles.links}>
                  <a
                    className={styles.link}
                    href="/login"
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    {t("Open sign-in")}
                  </a>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => void auth.refresh()}
                  >
                    {t("Refresh sign-in")}
                  </Button>
                </div>
              </div>
            )}
          </>
        )}
      </div>
      <p className={styles.tagline}>{t("The foundation for your agents.")}</p>
    </main>
  );
}
