import { NotificationList } from "@/components/notifications";

export default function NotificationsPage() {
  return (
    <>
      <h1 className="mb-4 text-2xl md:text-3xl">Notifications</h1>
      <NotificationList limit={50} />
    </>
  );
}
