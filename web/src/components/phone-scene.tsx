import type { Ref } from "react";
import { platePhoto, platePhotoSet } from "../lib/dishes";
import { formatRupees } from "../lib/profile";
import type { ShowcaseDish } from "../lib/showcase";
import { Mark } from "./ui/brand";

interface PhoneSceneProps {
  dish: ShowcaseDish;
  /** How far the chat has got (PHONE_STEPS). */
  step: number;
  ref: Ref<HTMLDivElement>;
}

/** Somebody asks for a dish on their phone, and it comes out over the edge. A picture of
 * the chat: everything it says is also written beside it. */
export function PhoneScene({ dish, step, ref }: PhoneSceneProps) {
  return (
    <div
      ref={ref}
      role="img"
      aria-label={`A chat on a phone. ${dish.ask}. Genie answers with ${dish.name}.`}
      className="phone-scene"
      data-step={step}
    >
      <div className="phone-disc" data-tone={dish.disc} />
      {/* A new dish starts a new chat, with nothing sliding over from the last one. */}
      <div className="phone" key={dish.name} aria-hidden="true">
        <div className="phone-body">
          <div className="phone-head">
            <Mark size={24} />
            Genie
          </div>
          <div className="phone-chat">
            <p>What do you feel like eating?</p>
            <p className="phone-mine" data-from="1">
              {dish.ask}
            </p>
            <div className="phone-reply">
              <span className="phone-dots thinking-dots" data-only="2">
                <span />
                <span />
                <span />
              </span>
              <p data-from="3">
                {dish.restaurant} has it for {formatRupees(dish.price)}. It takes {dish.minutes} minutes to cook.
              </p>
            </div>
            <div className="phone-card" data-from="4">
              <span className="phone-slot" data-tone={dish.disc} />
              <b>{dish.name.replace("Hyderabadi ", "")}</b>
              <span>{formatRupees(dish.price)}</span>
              <span className="phone-yes">Confirm order</span>
            </div>
          </div>
          <div className="phone-box">Ask for a dish</div>
        </div>
        <img
          className="phone-plate"
          src={platePhoto(dish.name, "large")}
          srcSet={platePhotoSet(dish.name)}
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
