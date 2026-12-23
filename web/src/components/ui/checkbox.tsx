import type { ComponentProps, ReactNode } from "react";

/** A choice made as part of a form, with a line on what it means. */
export function Checkbox({ children, hint, ...rest }: Omit<ComponentProps<"input">, "type" | "className"> & { children: ReactNode; hint: string }) {
  return (
    <label className="grid min-h-11 cursor-pointer grid-cols-[1.25rem_minmax(0,1fr)] items-start gap-x-3 has-disabled:cursor-not-allowed">
      <input {...rest} type="checkbox" className="mt-0.5 size-5 cursor-[inherit] accent-ink" />
      <span>
        <span className="font-semibold">{children}</span>
        <span className="block text-muted">{hint}</span>
      </span>
    </label>
  );
}
