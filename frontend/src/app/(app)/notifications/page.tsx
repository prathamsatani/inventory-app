import { NotificationList } from "@/components/notifications";

export default function NotificationsPage() {
  return (
    <>
      <h1 className="mb-4 text-2xl font-bold">Notifications</h1>
      <NotificationList limit={50} />
    </>
  );
}
