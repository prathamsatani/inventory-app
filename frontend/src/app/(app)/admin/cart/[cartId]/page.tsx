import { OrderedCart } from "@/components/admin/OrderedCart";

export default async function OrderedCartPage({ params }: { params: Promise<{ cartId: string }> }) {
  const { cartId } = await params;
  return <OrderedCart cartId={cartId} />;
}
