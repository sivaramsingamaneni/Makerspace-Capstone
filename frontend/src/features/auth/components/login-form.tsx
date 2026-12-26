"use client";

import { useState } from "react";
import { Eye, EyeOff } from "lucide-react";
import { createSubmissionGuard } from "./login-submit";

type LoginFormValues = {
  email: string;
  password: string;
};

export type LoginFormProps = {
  onSubmit?: (values: LoginFormValues) => void | Promise<void>;
  isLoading?: boolean;
  formError?: string;
  disabled?: boolean;
};

type FieldErrors = Partial<Record<keyof LoginFormValues, string>>;

const EMAIL_MAX_LENGTH = 255;
const PASSWORD_MAX_LENGTH = 128;

function validate(values: LoginFormValues): FieldErrors {
  const errors: FieldErrors = {};
  const email = values.email.trim();

  if (!email) {
    errors.email = "Enter your email address.";
  } else if (
    email.length < 3 ||
    email.length > EMAIL_MAX_LENGTH ||
    !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)
  ) {
    errors.email = "Enter a valid email address.";
  }

  if (!values.password) {
    errors.password = "Enter your password.";
  } else if (values.password.length > PASSWORD_MAX_LENGTH) {
    errors.password = "Password must be 128 characters or fewer.";
  }

  return errors;
}

export function LoginForm({
  onSubmit,
  isLoading = false,
  formError,
  disabled = false,
}: LoginFormProps) {
  const [values, setValues] = useState<LoginFormValues>({
    email: "",
    password: "",
  });
  const [errors, setErrors] = useState<FieldErrors>({});
  const [showPassword, setShowPassword] = useState(false);
  const [localFeedback, setLocalFeedback] = useState("");
  const [submissionGuard] = useState(createSubmissionGuard);

  const isDisabled = disabled || isLoading;
  const feedback = formError ?? localFeedback;

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();

    if (isDisabled || !submissionGuard.tryAcquire()) return;

    setLocalFeedback("");

    const nextErrors = validate(values);
    setErrors(nextErrors);

    if (Object.keys(nextErrors).length > 0) {
      submissionGuard.release();
      return;
    }

    if (onSubmit) {
      try {
        await onSubmit({
          email: values.email.trim(),
          password: values.password,
        });
      } finally {
        setValues((current) =>
          current.password ? { ...current, password: "" } : current,
        );
        submissionGuard.release();
      }
      return;
    }

    setLocalFeedback(
      "Authentication is not connected yet. Your credentials were not submitted.",
    );
    submissionGuard.release();
  }

  function updateValue(field: keyof LoginFormValues, value: string) {
    setValues((current) => ({ ...current, [field]: value }));
    setErrors((current) => {
      if (!current[field]) return current;
      const next = { ...current };
      delete next[field];
      return next;
    });
    setLocalFeedback("");
  }

  return (
    <form
      noValidate
      onSubmit={handleSubmit}
      aria-describedby={feedback ? "login-feedback" : undefined}
      className="space-y-5"
    >
      <div className="space-y-2">
        <label
          htmlFor="email"
          className="block text-[13px] font-medium text-foreground"
        >
          Email address
        </label>
        <input
          id="email"
          name="email"
          type="email"
          inputMode="email"
          autoComplete="email"
          required
          maxLength={EMAIL_MAX_LENGTH}
          value={values.email}
          onChange={(event) => updateValue("email", event.target.value)}
          disabled={isDisabled}
          aria-invalid={Boolean(errors.email)}
          aria-describedby={errors.email ? "email-error" : undefined}
          className="h-11 w-full rounded-md border border-control-border bg-white px-3 text-sm text-foreground placeholder:text-muted outline-none transition-shadow focus:border-accent focus:ring-2 focus:ring-accent/20 disabled:cursor-not-allowed disabled:bg-canvas"
          placeholder="you@example.com"
        />
        {errors.email ? (
          <p id="email-error" className="text-xs text-danger" role="alert">
            {errors.email}
          </p>
        ) : null}
      </div>

      <div className="space-y-2">
        <label
          htmlFor="password"
          className="block text-[13px] font-medium text-foreground"
        >
          Password
        </label>
        <div className="relative">
          <input
            id="password"
            name="password"
            type={showPassword ? "text" : "password"}
            autoComplete="current-password"
            required
            maxLength={PASSWORD_MAX_LENGTH}
            value={values.password}
            onChange={(event) => updateValue("password", event.target.value)}
            disabled={isDisabled}
            aria-invalid={Boolean(errors.password)}
            aria-describedby={errors.password ? "password-error" : undefined}
            className="h-11 w-full rounded-md border border-control-border bg-white px-3 pr-11 text-sm text-foreground placeholder:text-muted outline-none transition-shadow focus:border-accent focus:ring-2 focus:ring-accent/20 disabled:cursor-not-allowed disabled:bg-canvas"
            placeholder="Enter your password"
          />
          <button
            type="button"
            onClick={() => setShowPassword((visible) => !visible)}
            aria-label={showPassword ? "Hide password" : "Show password"}
            aria-pressed={showPassword}
            disabled={isDisabled}
            className="absolute right-1 top-1 inline-flex h-9 w-9 items-center justify-center rounded-md text-muted-strong transition-colors hover:bg-accent-soft hover:text-foreground disabled:cursor-not-allowed disabled:opacity-60"
          >
            {showPassword ? (
              <EyeOff size={18} strokeWidth={1.75} aria-hidden="true" />
            ) : (
              <Eye size={18} strokeWidth={1.75} aria-hidden="true" />
            )}
          </button>
        </div>
        {errors.password ? (
          <p id="password-error" className="text-xs text-danger" role="alert">
            {errors.password}
          </p>
        ) : null}
      </div>

      {feedback ? (
        <div
          id="login-feedback"
          role="status"
          aria-live="polite"
          className="rounded-md border border-accent/25 bg-accent-soft px-3 py-2.5 text-xs leading-5 text-foreground"
        >
          {feedback}
        </div>
      ) : null}

      <button
        type="submit"
        disabled={isDisabled}
        className="inline-flex h-11 w-full items-center justify-center rounded-md bg-accent px-4 text-sm font-medium text-accent-foreground transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-60"
      >
        {isLoading ? "Signing in…" : "Sign in"}
      </button>
    </form>
  );
}
