import { HistoryCart } from "@/components/history/HistoryCart";

export default async function HistoryCartPage({ params }: PageProps<"/history/[cartId]">) {
  const { cartId } = await params;
  return <HistoryCart cartId={cartId} />;
}
