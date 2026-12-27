import { Check, Pause, Play } from "lucide-react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { AccountMenu } from "../components/account-menu";
import { SkipLink } from "../components/app-layout";
import { PhoneScene } from "../components/phone-scene";
import { ApiError, api } from "../lib/api";
import { MAX_ASK_CHARS, saveAsk } from "../lib/ask";
import { useAuth } from "../lib/auth";
import { platePhoto, platePhotoSet } from "../lib/dishes";
import { ASKS, SHOWCASE, SHOWCASE_RULES, type ShowcaseRule, showcaseProblem } from "../lib/showcase";
import { sessionStore } from "../lib/status-lines";
import type { Me } from "../lib/types";
import { prefersStill, useAsking, usePhoneChat } from "../lib/use-home-show";
import "./home.css";

const ASKED = ASKS.map((a) => a.words);

/** The public home page. Typing a request here opens the chat with it, after signing in. */
export function HomePage() {
  const { user, loading } = useAuth();
  const navigate = useNavigate();
  const [text, setText] = useState("");
  const [paused, setPaused] = useState(prefersStill);
  const [writing, setWriting] = useState(false);
  const box = useRef<HTMLInputElement>(null);
  // Somebody using the box has it to themselves: the examples stop.
  const inUse = writing || text !== "";
  const asking = useAsking(ASKED, paused || inUse);
  const phone = usePhoneChat(paused);

  function onFind(e: FormEvent) {
    e.preventDefault();
    if (!text.trim()) return box.current?.focus();
    saveAsk(sessionStore(), text.trim());
    navigate("/chat");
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
            <div>
              <h1>Order food by asking</h1>
              <p className="home-lede">Twiggy finds food that fits you, and orders only when you say yes.</p>
              <form className="home-find" onSubmit={onFind}>
                <div className="home-box" data-example={!inUse || undefined}>
                  <input
                    ref={box}
                    aria-label="What do you feel like eating?"
                    placeholder="Spicy, veg, under ₹300"
                    maxLength={MAX_ASK_CHARS}
                    value={text}
                    onChange={(e) => setText(e.target.value)}
                    onFocus={() => setWriting(true)}
                    onBlur={() => setWriting(false)}
                  />
                  {/* An example being typed. The box itself is empty until somebody writes in it. */}
                  <span className="home-example" aria-hidden="true">
                    <span className="home-caret" />
                    <span ref={asking.words} />
                  </span>
                </div>
                <button type="submit" className="home-cta" data-tone="gold">
                  Find food
                </button>
              </form>
              {!user && !loading && <DemoButton />}
            </div>
            <div className="home-pic" data-circle={ASKS[asking.now]?.circle} ref={asking.plates}>
              {ASKS.map((a, i) => (
                <img
                  key={a.dish}
                  data-on={i === asking.now || undefined}
                  src={platePhoto(a.dish, "large")}
                  alt={i === asking.now ? a.dish : ""}
                  aria-hidden={i !== asking.now}
                  fetchPriority={i === 0 ? "high" : "low"}
                  width={600}
                  height={600}
                />
              ))}
              <button type="button" aria-label={paused ? "Play motion" : "Pause motion"} onClick={() => setPaused(!paused)}>
                {paused ? (
                  <Play aria-hidden="true" size={16} fill="currentColor" strokeWidth={0} />
                ) : (
                  <Pause aria-hidden="true" size={16} fill="currentColor" strokeWidth={0} />
                )}
              </button>
            </div>
          </div>
        </section>

        <section className="home-once">
          <div className="home-wide">
            <div>
              <h2>One chat, from craving to order</h2>
              <p>
                Twiggy asks when it needs to, then shows you the full bill. Nothing is ordered until you confirm it, and
                anything above ₹2,000 is asked twice.
              </p>
            </div>
            <PhoneScene step={phone.step} ref={phone.scene} />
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

/** Signs the visitor in to a new account with its profile filled in. */
function DemoButton() {
  const { refresh } = useAuth();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onTry() {
    setError(null);
    setBusy(true);
    try {
      await api<Me>("/api/auth/demo", { method: "POST", body: {} });
      await refresh();
      navigate("/chat");
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't open the demo. Try again.");
      setBusy(false);
    }
  }

  return (
    <div className="home-demo">
      <button type="button" aria-busy={busy} disabled={busy} onClick={onTry}>
        {busy ? "Opening the demo" : "Try the demo"}
      </button>
      {error ? <p role="alert">{error}</p> : <p>No sign-up. Starts as a vegetarian in Bengaluru who avoids peanuts.</p>}
    </div>
  );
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
          <span aria-live="polite">{left === SHOWCASE.length ? "All six" : left} of these can be ordered.</span>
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
