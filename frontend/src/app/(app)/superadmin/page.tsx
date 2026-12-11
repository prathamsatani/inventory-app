import { getMe } from "@/lib/api/server";
import { SUPERADMIN_LINKS, allowed } from "@/lib/nav";
import { HubTiles } from "@/components/HubTiles";

export default async function SuperadminHome() {
  const me = await getMe();
  return <HubTiles title="Superadmin" links={allowed(SUPERADMIN_LINKS, me.permissions)} />;
}
