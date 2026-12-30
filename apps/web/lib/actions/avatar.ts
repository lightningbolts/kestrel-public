"use server";
// Saves or clears the signed-in reader's custom profile picture. The image is cropped and
// compressed in the browser before upload; the server validates the format and size ceiling
// and writes only the session user's own app.users row (users_self RLS policy).
import { revalidatePath } from "next/cache";
import { currentUserId } from "@/lib/auth";
import { isValidAvatarUrl, saveAvatar } from "@/lib/data/account";

export async function saveAvatarAction(avatarUrl: string | null): Promise<{ ok: boolean; error?: string }> {
  const userId = await currentUserId();
  if (!userId) return { ok: false, error: "Sign in to update your profile picture." };
  if (avatarUrl !== null && !isValidAvatarUrl(avatarUrl)) {
    return { ok: false, error: "Image must be a compressed WebP, JPEG, or PNG under 64 KB." };
  }
  try {
    await saveAvatar(userId, avatarUrl);
    revalidatePath("/account");
    revalidatePath("/", "layout");
    return { ok: true };
  } catch {
    return { ok: false, error: "Could not save profile picture. Try again." };
  }
}
