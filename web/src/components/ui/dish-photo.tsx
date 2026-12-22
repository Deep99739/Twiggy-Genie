import { Utensils } from "lucide-react";
import { dishPhoto } from "../../lib/dishes";

interface DishPhotoProps {
  name: string | null;
  size?: "small" | "large";
  /** Size, shape and corners: the photo fills them. */
  className?: string;
  /** Below the first screen: fetch it when it is needed. */
  lazy?: boolean;
}

/** A true photo of a dish, filling its box. Decorative: the dish's name is always written
 * beside it. Anything without a photo gets a plain tile. */
export function DishPhoto({ name, size = "small", className = "", lazy = false }: DishPhotoProps) {
  const src = dishPhoto(name, size);
  if (src === null) {
    return (
      <span aria-hidden="true" className={`grid shrink-0 place-items-center bg-cream text-muted ${className}`}>
        <Utensils size={size === "small" ? 20 : 32} strokeWidth={1.5} />
      </span>
    );
  }
  const px = size === "small" ? 240 : 960;
  return (
    <img
      src={src}
      alt=""
      width={px}
      height={px}
      decoding="async"
      loading={lazy ? "lazy" : undefined}
      className={`block shrink-0 bg-cream object-cover ${className}`}
    />
  );
}
