import { HistoryList } from "@/components/history/HistoryList";

export default async function HistoryPage({ searchParams }: PageProps<"/history">) {
  const { mine } = await searchParams;
  return <HistoryList mine={mine === "1"} />;
}
