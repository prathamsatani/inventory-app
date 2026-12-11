"use client";

/** Accessible tab bar; render the active panel yourself. Panel should have id `${id}-panel` and aria-labelledby `${id}-tab-${value}`. */
export function Tabs<T extends string>({
  id,
  tabs,
  value,
  onChange,
}: {
  id: string;
  tabs: { value: T; label: string }[];
  value: T;
  onChange: (v: T) => void;
}) {
  return (
    <div role="tablist" className="flex w-full gap-1 overflow-x-auto rounded-xl bg-surface-2 p-1 sm:w-fit">
      {tabs.map((t) => (
        <button
          key={t.value}
          role="tab"
          id={`${id}-tab-${t.value}`}
          type="button"
          aria-selected={value === t.value}
          aria-controls={`${id}-panel`}
          tabIndex={value === t.value ? 0 : -1}
          onClick={() => onChange(t.value)}
          onKeyDown={(e) => {
            const i = tabs.findIndex((x) => x.value === value);
            const n = e.key === "ArrowRight" ? i + 1 : e.key === "ArrowLeft" ? i - 1 : null;
            if (n !== null) {
              const next = tabs[(n + tabs.length) % tabs.length];
              onChange(next.value);
              document.getElementById(`${id}-tab-${next.value}`)?.focus();
            }
          }}
          className={`min-h-9 flex-1 whitespace-nowrap rounded-lg px-4 py-1.5 text-sm font-medium transition-colors sm:flex-none ${
            value === t.value ? "bg-surface text-foreground shadow-card" : "text-muted hover:text-foreground"
          }`}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}
