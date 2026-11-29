import { redirect } from "next/navigation";

/** Uploading lives on the overview now; old links and bookmarks land there. */
export default function UploadPage() {
  redirect("/overview");
}
