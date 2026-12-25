"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import type { LoginRequest } from "@/types/auth";
import { useAuth } from "@/providers/auth-provider";
import {
  clearSignOutIntent,
  getSignOutIntent,
} from "@/providers/auth-signout-intent";
import { LoginForm } from "./login-form";
import { loginErrorMessage } from "./login-error";
import {
  getAuthPresentation,
  restorationMessage,
} from "./auth-presentation";

function AuthStatePanel({
  heading,
  description,
  loading = false,
}: {
  heading: string;
  description: string;
  loading?: boolean;
}) {
  return (
    <div
      role="status"
      aria-live="polite"
      className="space-y-4 rounded-md border border-border bg-white px-4 py-5 text-center"
    >
      {loading ? (
        <span
          className="mx-auto block h-6 w-6 animate-spin rounded-full border-2 border-accent-soft border-t-accent motion-reduce:animate-none"
          aria-hidden="true"
        />
      ) : null}
      <div className="space-y-2">
        <h1
          id="login-heading"
          className="text-[20px] font-semibold leading-6 tracking-[-0.02em] text-foreground"
        >
          {heading}
        </h1>
        <p className="text-sm leading-5 text-muted-strong">{description}</p>
      </div>
    </div>
  );
}

function LoginHeading() {
  return (
    <div className="mb-8">
      <h1
        id="login-heading"
        className="text-[26px] font-semibold leading-8 tracking-[-0.03em] text-foreground"
      >
        Welcome back.
      </h1>
      <p className="mt-2 text-sm text-muted-strong">
        Sign in to continue to your workspace.
      </p>
    </div>
  );
}

export function LoginScreen() {
  const router = useRouter();
  const { login, state, status } = useAuth();
  const mountedRef = useRef(true);
  const navigationStartedRef = useRef(false);
  const [formError, setFormError] = useState<string>();

  useEffect(() => {
    mountedRef.current = true;

    const confirmedIntent = getSignOutIntent();
    if (confirmedIntent?.status === "confirmed") {
      clearSignOutIntent(confirmedIntent.id);
    }

    if (status === "authenticated" && !navigationStartedRef.current) {
      navigationStartedRef.current = true;
      router.replace("/");
    }

    return () => {
      mountedRef.current = false;
    };
  }, [router, status]);

  function navigateToWorkspace() {
    if (!mountedRef.current || navigationStartedRef.current) return;

    navigationStartedRef.current = true;
    router.replace("/");
  }

  async function handleSubmit(credentials: LoginRequest): Promise<void> {
    if (!mountedRef.current) return;

    setFormError(undefined);

    try {
      await login(credentials);

      navigateToWorkspace();
    } catch (error) {
      if (mountedRef.current) {
        setFormError(loginErrorMessage(error));
      }
    }
  }

  const presentation = getAuthPresentation(state);

  if (presentation === "initializing") {
    return (
      <AuthStatePanel
        heading="Checking your session"
        description="Please wait while we securely connect to your workspace."
        loading
      />
    );
  }

  if (presentation === "logging-out") {
    return (
      <AuthStatePanel
        heading="Signing out"
        description="Please wait while we securely end your workspace session."
        loading
      />
    );
  }

  if (presentation === "authenticated") {
    return (
      <AuthStatePanel
        heading="Opening your workspace"
        description="Your session is verified. Redirecting you now."
        loading
      />
    );
  }

  if (state.status === "recoverable-error") {
    const message = restorationMessage(
      state.error,
      state.partialAuthentication,
      state.source,
    );
    return (
      <AuthStatePanel
        heading={message.heading}
        description={message.description}
      />
    );
  }

  return (
    <>
      <LoginHeading />
      <LoginForm
        onSubmit={handleSubmit}
        isLoading={status === "authenticating"}
        formError={formError}
      />
    </>
  );
}
