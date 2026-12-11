"use client";
import { useRouter } from "next/navigation";
import { api, useApi } from "@/lib/api/client";
import type { Page, Vendor } from "@/lib/api/types";
import { useSession } from "@/lib/session";
import { useSubmit } from "@/lib/useSubmit";
import { Button, EmptyState, ErrorState, FormError, Input, Spinner, useToast } from "@/components/ui";

/** My vendors (FR-OWN-3, FR-OWN-4): the shops whose items go to my cart, the unowned ones I can
 * claim, and my cart label. */
export function VendorsScreen() {
  const { me } = useSession();
  const router = useRouter();
  const toast = useToast();
  const label = useSubmit();
  const { data, error, isLoading, mutate } = useApi<Page<Vendor>>("/vendors?limit=200");

  async function act(v: Vendor, what: "claim" | "release") {
    try {
      await api.post(`/vendors/${v.id}/${what}`);
      toast(what === "claim" ? `${v.name} is yours` : `Released ${v.name}`);
    } catch (e) {
      toast(e instanceof Error ? e.message : "Something went wrong", true);
    }
    await mutate();
  }

  if (isLoading && !data) return <Spinner />;
  if (error && !data) return <ErrorState error={error} onRetry={() => mutate()} />;
  const mine = data?.items.filter((v) => v.owner?.id === me.id) ?? [];
  const unowned = data?.items.filter((v) => !v.owner && v.is_active) ?? [];
  const row = (v: Vendor, action: "claim" | "release") => (
    <li key={v.id} className="flex items-center justify-between gap-2 p-3 text-sm">
      <span>
        {v.name}
        {!v.is_active && <span className="text-muted"> · inactive</span>}
      </span>
      <Button variant={action === "claim" ? "secondary" : "ghost"} className="min-h-8 px-3 py-1" onClick={() => act(v, action)}>
        {action === "claim" ? "Claim" : "Release"}
      </Button>
    </li>
  );

  return (
    <div className="max-w-2xl space-y-8">
      <h1 className="text-2xl md:text-3xl">My vendors</h1>
      <p className="text-sm text-muted">Items from your shops go to your cart. Each shop has one owner.</p>

      <form
        className="flex items-end gap-2"
        onSubmit={async (e) => {
          e.preventDefault();
          const v = String(new FormData(e.currentTarget).get("cart_label") ?? "").trim();
          if (await label.run(() => api.patch("/users/me", { cart_label: v || null }))) {
            toast("Cart label saved");
            router.refresh();
          }
        }}
      >
        <div className="flex-1">
          <Input
            label="Cart label"
            name="cart_label"
            maxLength={40}
            defaultValue={me.cart_label ?? ""}
            hint={`Names your cart, e.g. “Groceries”. Empty: “${me.fname}’s cart”.`}
            error={label.fields.cart_label}
          />
        </div>
        <Button type="submit" disabled={label.busy}>
          Save
        </Button>
      </form>
      <FormError message={label.error} />

      <section aria-labelledby="mine-h" className="space-y-2">
        <h2 id="mine-h" className="text-lg font-semibold">
          Your shops
        </h2>
        {mine.length ? (
          <ul className="divide-y divide-border rounded-xl border border-border bg-surface shadow-card">{mine.map((v) => row(v, "release"))}</ul>
        ) : (
          <EmptyState title="You don’t look after any shops yet">Claim one below to open a cart.</EmptyState>
        )}
        <p className="text-xs text-muted">A shop can’t be released while your open cart has items or requests for it.</p>
      </section>

      <section aria-labelledby="unowned-h" className="space-y-2">
        <h2 id="unowned-h" className="text-lg font-semibold">
          Shops without an owner
        </h2>
        {unowned.length ? (
          <ul className="divide-y divide-border rounded-xl border border-border bg-surface shadow-card">{unowned.map((v) => row(v, "claim"))}</ul>
        ) : (
          <p className="text-sm text-muted">Every shop has an owner.</p>
        )}
      </section>
    </div>
  );
}
