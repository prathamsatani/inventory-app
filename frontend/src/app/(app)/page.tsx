import { serverGet } from "@/lib/api/server";
import type { CartView } from "@/lib/api/types";
import { CartScreen } from "@/components/cart/CartScreen";

export default async function HomePage() {
  const { data } = await serverGet<CartView>("/carts/current");
  return <CartScreen initial={data} />;
}
