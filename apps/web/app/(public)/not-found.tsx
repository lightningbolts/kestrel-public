// Inside the public layout, so a missing bill or person keeps the site's navigation.
import { NotFoundPage } from "@/components/ErrorPages";

export const metadata = { title: "Page not found" };

export default function NotFound() {
  return <NotFoundPage />;
}
