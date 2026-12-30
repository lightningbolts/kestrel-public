// Spec section 8 names the profile `/reps/[id]`; section 17 shares it with the workspace as
// `/people/[id]`. One page serves both: this address sends the reader there (decision 0009).
import { notFound, permanentRedirect } from "next/navigation";
import * as route from "@/lib/route";

export const metadata = { title: "Your legislators" };

export default route.public(async function RepRedirect({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^[0-9a-f-]{36}$/i.test(id)) notFound();
  permanentRedirect(`/people/${id}`);
});
