import { platePhoto, platePhotoSet } from "../../lib/dishes";

interface PlateProps {
  name: string | null;
  size?: "small" | "large";
  /** How wide the plate is shown, for a size between the two: the browser picks the file. */
  sizes?: string;
  className?: string;
}

/** A dish from above, or the empty plate when there is no true photo of it. Decorative:
 * the dish's name is always written beside it. */
export function Plate({ name, size = "small", sizes, className = "" }: PlateProps) {
  return (
    <img
      src={platePhoto(name, size)}
      srcSet={sizes && platePhotoSet(name)}
      sizes={sizes}
      alt=""
      width={size === "small" ? 240 : 900}
      height={size === "small" ? 240 : 900}
      decoding="async"
      className={`block shrink-0 object-contain ${className}`}
    />
  );
}
