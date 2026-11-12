import { PrintSummary } from "@/components/history/PrintSummary";

export default async function PrintPage({ params }: PageProps<"/history/[cartId]/print">) {
  const { cartId } = await params;
  return <PrintSummary cartId={cartId} />;
}
