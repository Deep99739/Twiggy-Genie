import { Check, Pause, Play } from "lucide-react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { AccountMenu } from "../components/account-menu";
import { SkipLink } from "../components/app-layout";
import { RuleList } from "../components/rule-list";
import { MAX_ASK_CHARS, saveAsk } from "../lib/ask";
import { useAuth } from "../lib/auth";
import { platePhoto, platePhotoSet } from "../lib/dishes";
import { formatRupees } from "../lib/profile";
import { SHOWCASE, SHOWCASE_RULES, type ShowcaseRule, allergenFact, showcaseProblem } from "../lib/showcase";
import { sessionStore } from "../lib/status-lines";
import { usePlateTravel } from "../lib/use-plate-travel";
import "./home.css";

const PLATE_SECONDS = 5;

function prefersStill(): boolean {
  return matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/** The public home page. Typing a request here opens the chat with it, after signing in. */
export function HomePage() {
  const { user, loading } = useAuth();
  const navigate = useNavigate();
  const { now, was, show, paused, togglePaused } = usePlates();
  const [text, setText] = useState("");
  const box = useRef<HTMLInputElement>(null);
  const plate = useRef<HTMLDivElement>(null);
  const landing = useRef<HTMLDivElement>(null);
  usePlateTravel(plate, landing);
  const dish = SHOWCASE[now] ?? SHOWCASE[0];
  if (!dish) return null;

  function ask(request: string) {
    saveAsk(sessionStore(), request);
    navigate("/chat");
  }

  function onFind(e: FormEvent) {
    e.preventDefault();
    if (text.trim()) ask(text.trim());
    else box.current?.focus();
  }

  return (
    <div className="home">
      <SkipLink />
      <header className="home-top">
        <div className="home-wide">
          <Link to="/" className="home-logo">
            Twiggy
          </Link>
          <nav aria-label="Main">
            <button type="button" className="home-pause" aria-label={paused ? "Play motion" : "Pause motion"} onClick={togglePaused}>
              {paused ? (
                <Play aria-hidden="true" size={18} fill="currentColor" strokeWidth={0} />
              ) : (
                <Pause aria-hidden="true" size={18} fill="currentColor" strokeWidth={0} />
              )}
            </button>
            <Link to="/connect" className="home-connect">
              Connect Claude
            </Link>
            <Link to={user ? "/chat" : "/login"} className={`home-enter ${loading ? "invisible" : ""}`}>
              {user ? "Open Twiggy" : "Log in"}
            </Link>
            {user && <AccountMenu user={user} onDark />}
          </nav>
        </div>
      </header>

      <main id="main" tabIndex={-1} className="outline-none">
        <section className="home-open">
          <div className="home-wide">
            <div className="home-words">
              <h1>Order food by asking</h1>
              <p className="home-lede">Twiggy finds food that fits you, and orders only when you say yes.</p>
              <form className="home-find" onSubmit={onFind}>
                <input
                  ref={box}
                  aria-label="What do you feel like eating?"
                  placeholder="Spicy, veg, under ₹300"
                  maxLength={MAX_ASK_CHARS}
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                />
                <button type="submit" className="home-cta" data-tone="gold">
                  Find food
                </button>
              </form>
              <div className="home-picks" role="group" aria-label="Choose a plate">
                {SHOWCASE.map((d, i) => (
                  <button key={d.name} type="button" aria-pressed={i === now} aria-label={`Show ${d.name}`} onClick={() => show(i)}>
                    <img src={platePhoto(d.name)} alt="" width={56} height={56} />
                  </button>
                ))}
              </div>
              <p className="home-name" key={dish.name}>
                <b>{dish.name}</b> {formatRupees(dish.price)} in {dish.city}
              </p>
            </div>
            <div className="home-pic">
              <div className="home-disc" data-tone={dish.disc} />
              <div className="home-stage" ref={plate}>
                {SHOWCASE.map((d, i) => (
                  <img
                    key={d.name}
                    className={i === now ? "in" : i === was ? "out" : undefined}
                    src={platePhoto(d.name, "large")}
                    alt={i === now ? d.name : ""}
                    aria-hidden={i !== now}
                    fetchPriority={i === 0 ? "high" : "low"}
                    width={600}
                    height={600}
                  />
                ))}
              </div>
            </div>
          </div>
        </section>

        <section className="home-once">
          <div className="home-wide">
            <div>
              <h2>Ask once. Get one good answer.</h2>
              <div className="home-lines">
                <p className="home-mine">{dish.ask}</p>
                <p>
                  {dish.restaurant} has {dish.name} for {formatRupees(dish.price)}. It takes {dish.minutes} minutes to cook.
                </p>
              </div>
            </div>
            <div className="home-ticket">
              <div className="home-land" ref={landing}>
                <img src={platePhoto(dish.name, "large")} srcSet={platePhotoSet(dish.name)} sizes="15rem" alt="" width={240} height={240} />
              </div>
              <h3>
                <span>{dish.name}</span>
                <span className="tabular">{formatRupees(dish.price)}</span>
              </h3>
              <p>
                {dish.restaurant}, {dish.city}. {allergenFact(dish.allergens)}.
              </p>
              <RuleList className="my-5" rules={dish.checks.map((text) => ({ ok: true, text }))} />
              <button type="button" className="home-cta" onClick={() => ask(dish.ask)}>
                Order this
              </button>
            </div>
          </div>
        </section>

        <RulesSection />

        <section className="home-join">
          <div className="home-wide">
            <div>
              <h2>Use it inside the assistant you already have</h2>
              <p>Works with Claude, Cursor and other MCP apps.</p>
            </div>
            <Link className="home-cta" to="/connect">
              Connect Claude
            </Link>
          </div>
        </section>

        <ClosingSection />
      </main>

      <footer>
        <div className="home-wide">
          <p>This is a demo. Restaurants are sample data and no real food is delivered.</p>
          <p>
            Plates on this page from Unsplash by @noshcaterers, @zoshuacolah, @vathikulam, @kalakriti_productions, @magictype,
            @rimshaj123, @mekalluakella, @dischef, @itworkonline, @chetanya_designs, @sillynickdobie and
            @servetphotograph. <Link to="/photos">All photo credits</Link>
          </p>
        </div>
      </footer>
    </div>
  );
}

/** Which plate is showing. Plates change on their own until somebody picks one, pauses, or
 * starts reading down the page. */
function usePlates() {
  const [{ now, was }, set] = useState({ now: 0, was: -1 });
  const [paused, setPaused] = useState(prefersStill);
  const [picked, setPicked] = useState(false);

  useEffect(() => {
    if (paused || picked) return;
    const timer = setInterval(() => {
      if (document.hidden || scrollY >= 80) return;
      set((s) => ({ now: (s.now + 1) % SHOWCASE.length, was: s.now }));
    }, PLATE_SECONDS * 1000);
    return () => clearInterval(timer);
  }, [paused, picked]);

  return {
    now,
    was,
    paused,
    togglePaused: () => setPaused((p) => !p),
    show(i: number) {
      setPicked(true);
      set((s) => (i === s.now ? s : { now: i, was: s.now }));
    },
  };
}

/** Try the rules on the six plates: what Twiggy does with every order. */
function RulesSection() {
  const [rules, setRules] = useState<ReadonlySet<ShowcaseRule>>(() => new Set<ShowcaseRule>(["veg"]));
  const left = SHOWCASE.filter((d) => showcaseProblem(d, rules) === null).length;

  function toggle(rule: ShowcaseRule) {
    setRules((all) => {
      const next = new Set(all);
      if (!next.delete(rule)) next.add(rule);
      return next;
    });
  }

  return (
    <section className="home-keep">
      <div className="home-wide">
        <div className="home-keep-top">
          <h2>Every order is checked against your rules</h2>
          <div>
            <p>Set your diet and allergies once. Try it on these six.</p>
            <div className="home-chips" role="group" aria-label="Rules">
              {SHOWCASE_RULES.map(({ value, label }) => (
                <button key={value} type="button" aria-pressed={rules.has(value)} onClick={() => toggle(value)}>
                  <Check aria-hidden="true" size={18} strokeWidth={2.5} />
                  {label}
                </button>
              ))}
            </div>
          </div>
        </div>
        <ul className="home-six">
          {SHOWCASE.map((d) => {
            const problem = showcaseProblem(d, rules);
            return (
              <li key={d.name} data-blocked={problem !== null || undefined}>
                <img
                  src={platePhoto(d.name, "large")}
                  srcSet={platePhotoSet(d.name)}
                  sizes="11.25rem"
                  alt=""
                  width={180}
                  height={180}
                  loading="lazy"
                />
                <b>{d.name.replace("Hyderabadi ", "")}</b>
                <span>{problem ?? "Can be ordered"}</span>
              </li>
            );
          })}
        </ul>
        <p className="home-after">
          <span aria-live="polite">{left === SHOWCASE.length ? "All six" : left} of these can be ordered.</span> If a
          total goes above your budget, or above ₹2,000, Twiggy asks you a second time.
        </p>
      </div>
    </section>
  );
}

/** The closing circle opens once, when it is reached. */
function ClosingSection() {
  const section = useRef<HTMLElement>(null);
  useEffect(() => {
    const el = section.current;
    if (!el || prefersStill() || el.getBoundingClientRect().top < innerHeight) return;
    el.dataset.shut = "";
    const seen = new IntersectionObserver(
      ([entry]) => {
        if (!entry?.isIntersecting) return;
        delete el.dataset.shut;
        seen.disconnect();
      },
      { threshold: 0.3 },
    );
    seen.observe(el);
    return () => {
      seen.disconnect();
      delete el.dataset.shut;
    };
  }, []);

  return (
    <section className="home-last" ref={section}>
      <div className="home-wide">
        <h2>What do you feel like eating?</h2>
        <Link className="home-cta" to="/chat">
          Start an order
        </Link>
      </div>
    </section>
  );
}
