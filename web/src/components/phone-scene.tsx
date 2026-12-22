import { type Ref, useLayoutEffect, useRef } from "react";
import { platePhoto, platePhotoSet } from "../lib/dishes";
import { type ChatPart, LAST_STEP, partsAt } from "../lib/phone-chat";
import { formatRupees } from "../lib/profile";
import { PHONE_ORDER } from "../lib/showcase";
import { prefersStill } from "../lib/use-home-show";
import { Mark } from "./ui/brand";

interface PhoneSceneProps {
  /** How many steps of the chat have happened (PHONE_CHAT). */
  step: number;
  ref: Ref<HTMLDivElement>;
}

const { name, restaurant, rating, price, delivery, minutes } = PHONE_ORDER;
const TOTAL = price + delivery;

/** A whole order on a phone, from the first message on. Once it is placed, the food comes
 * out over the phone's edge. */
export function PhoneScene({ step, ref }: PhoneSceneProps) {
  const chat = useRef<HTMLDivElement>(null);
  const height = useRef(0);

  // The chat grows from the bottom: what was there slides up by as much as was added.
  useLayoutEffect(() => {
    const el = chat.current;
    if (!el) return;
    const grown = el.offsetHeight - height.current;
    height.current = el.offsetHeight;
    if (grown <= 0 || step === 0 || prefersStill()) return;
    el.animate([{ transform: `translateY(${grown}px)` }, { transform: "none" }], {
      duration: 520,
      easing: "cubic-bezier(0.23, 1, 0.32, 1)",
    });
  }, [step]);

  return (
    <div
      ref={ref}
      role="img"
      aria-label={`A chat on a phone. Somebody asks for a creamy dinner with chicken, under ₹300. Genie suggests ${name} for ${formatRupees(price)}, shows the bill, and places the order after it is confirmed.`}
      className="phone-scene"
      data-placed={step === LAST_STEP || undefined}
    >
      <div className="phone-disc" />
      <div className="phone" aria-hidden="true">
        <div className="phone-body">
          <div className="phone-head">
            <Mark size={24} />
            Genie
          </div>
          <div className="phone-window">
            <div className="phone-chat" ref={chat}>
              {partsAt(step).map(({ part, at }) => (
                <Part key={at} part={part} />
              ))}
            </div>
          </div>
          <div className="phone-box">Ask for a dish</div>
        </div>
        <img
          className="phone-plate"
          src={platePhoto(name, "large")}
          srcSet={platePhotoSet(name)}
          sizes="22rem"
          alt=""
          width={352}
          height={352}
          loading="lazy"
        />
      </div>
    </div>
  );
}

function Part({ part }: { part: ChatPart }) {
  switch (part.kind) {
    case "me":
      return <p className="phone-mine">{part.text}</p>;
    case "genie":
      return <p>{part.text}</p>;
    case "thinking":
      return (
        <span className="phone-dots thinking-dots">
          <span />
          <span />
          <span />
        </span>
      );
    case "dish":
      return (
        <div className="phone-dish">
          <p>This one is rated {rating} and fits.</p>
          <img src={platePhoto(name)} alt="" width={64} height={64} />
          <b>{name}</b>
          <span>
            {restaurant}, {formatRupees(price)}
          </span>
        </div>
      );
    case "bill":
      return (
        <dl className="phone-bill">
          <div>
            <dt>{name}</dt>
            <dd>{formatRupees(price)}</dd>
          </div>
          <div>
            <dt>Delivery</dt>
            <dd>{delivery === 0 ? "Free" : formatRupees(delivery)}</dd>
          </div>
          <div>
            <dt>Total</dt>
            <dd>{formatRupees(TOTAL)}</dd>
          </div>
          <div className="phone-yes">Confirm order</div>
        </dl>
      );
    case "placed":
      return (
        <p className="phone-placed">
          <b>Order placed</b>
          <span>About {minutes} min left</span>
        </p>
      );
  }
}
