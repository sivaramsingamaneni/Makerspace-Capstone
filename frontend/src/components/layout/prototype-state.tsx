"use client";

import { createContext, useContext, useState } from "react";

type PrototypeState = {
  demoMode: boolean;
  opaque: boolean;
  setDemoMode: (value: boolean) => void;
  setOpaque: (value: boolean) => void;
};

const PrototypeStateContext = createContext<PrototypeState | null>(null);

export function PrototypeStateProvider({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  const [demoMode, setDemoMode] = useState(false);
  const [opaque, setOpaque] = useState(false);

  return (
    <PrototypeStateContext.Provider
      value={{ demoMode, opaque, setDemoMode, setOpaque }}
    >
      {children}
    </PrototypeStateContext.Provider>
  );
}

export function usePrototypeState() {
  const state = useContext(PrototypeStateContext);

  if (!state) {
    throw new Error(
      "usePrototypeState must be used inside PrototypeStateProvider",
    );
  }

  return state;
}
