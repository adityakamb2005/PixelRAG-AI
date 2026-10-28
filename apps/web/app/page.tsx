import { Application } from "@/components/application";
import { publicConfig } from "@/lib/config";
export const dynamic = "force-dynamic";
export default function Page() {
  return <Application settings={publicConfig()} />;
}
