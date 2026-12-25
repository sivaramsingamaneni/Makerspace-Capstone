import { getNavigationItem } from "./navigation-config";
import { ModulePlaceholder } from "./module-placeholder";

export function ModulePage({ href }: { href: string }) {
  const item = getNavigationItem(href);

  if (!item) {
    throw new Error(`Missing navigation metadata for route: ${href}`);
  }

  return <ModulePlaceholder item={item} />;
}
