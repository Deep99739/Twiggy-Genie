import type { ComponentProps, ReactNode } from "react";

/** An on/off setting with its label. A real checkbox underneath, announced as a switch. */
export function Switch({ children, className = "", ...rest }: Omit<ComponentProps<"input">, "type" | "role"> & { children: ReactNode }) {
  return (
    <label className={`inline-flex min-h-11 cursor-pointer items-center gap-3 font-semibold has-disabled:cursor-wait ${className}`}>
      <input
        {...rest}
        type="checkbox"
        role="switch"
        className="relative h-7 w-12 shrink-0 cursor-[inherit] appearance-none rounded-full bg-muted transition-colors duration-200 before:absolute before:top-1 before:left-1 before:size-5 before:rounded-full before:bg-canvas before:transition-transform before:duration-200 before:ease-out-strong checked:bg-ink checked:before:translate-x-5"
      />
      {children}
    </label>
  );
}
