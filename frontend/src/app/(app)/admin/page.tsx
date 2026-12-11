import { getMe } from "@/lib/api/server";
import { ADMIN_LINKS, allowed } from "@/lib/nav";
import { HubTiles } from "@/components/HubTiles";

export default async function AdminHome() {
  const me = await getMe();
  return <HubTiles title="Admin" links={allowed(ADMIN_LINKS, me.permissions)} />;
}
