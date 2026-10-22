/** Stylized SVG portrait per Bot role — flat-color character icons.
 * Each portrait is 56x56, shows a figure with one signature accessory
 * matching the role's domain. Pure inline SVG, no external assets.
 *
 * A portrait can be REPLACED with an uploaded image: the user picks one
 * and every surface that shows this role -- the team list, a thread's
 * crew strip, the conversation feed -- shows it instead. The drawn
 * portrait stays the default, and it is still what an image that fails
 * to load falls back to.
 */
import React, { useEffect, useState } from "react";
import { useAvatarUrl } from "./lib/avatars";
import { resolveRole } from "./roles";

type Props = { role: string; size?: number };

export { resolveRole };

// Shared palette so portraits feel like a team
const COLOR = {
  bg: "#0E1212",
  skin: "#E5C7A8",
  skinHi: "#F1D9BC",
  hair: "#2A2A2A",
  suit: "#1E293B",
  shirt: "#FFFFFF",
  accent: "#4ADE80",
  accent2: "#67E8F9",
  violet: "#A78BFA",
  amber: "#FBBF24",
  outline: "#0A0D0D",
};

const SHIRT_ROLES = new Set([
  "Chief of Staff", "Writer", "Marketer",
  "Finance", "QA", "Integrator", "Ops"
]);

function Wrap({ children, size }: { children: React.ReactNode; size: number }) {
  // The clip path needs a unique id: a crew view renders a dozen
  // portraits on one page, and a repeated DOM id makes every one of
  // them resolve to the first one.
  const cid = React.useId().replace(/:/g, "");
  return (
    <svg viewBox="0 0 56 56" width={size} height={size} xmlns="http://www.w3.org/2000/svg" aria-hidden>
      <defs>
        <clipPath id={cid}><circle cx="28" cy="28" r="27" /></clipPath>
      </defs>
      <g clipPath={`url(#${cid})`}>
        <rect width="56" height="56" fill={COLOR.bg} />
        {/* soft halo */}
        <circle cx="28" cy="28" r="22" fill="#FFFFFF" fillOpacity="0.025" />
        {children}
      </g>
      <circle cx="28" cy="28" r="27" fill="none" stroke="rgba(255,255,255,0.06)" />
    </svg>
  );
}

function Body({ suit = true, color = COLOR.suit }: { suit?: boolean; color?: string }) {
  return (
    <g>
      {/* shoulders / torso */}
      <path d={`M8 56 L8 44 C8 38 12 34 18 32 L18 56 Z`} fill={suit ? color : COLOR.shirt} />
      <path d={`M48 56 L48 44 C48 38 44 34 38 32 L38 56 Z`} fill={suit ? color : COLOR.shirt} />
      <path d="M18 32 L18 56 L38 56 L38 32 Z" fill={suit ? COLOR.shirt : COLOR.shirt} />
      {suit && (
        <>
          {/* lapels */}
          <path d="M22 32 L28 38 L34 32" stroke={COLOR.suit} strokeWidth="1" fill="none" opacity=".5" />
          {/* tie / center seam */}
          <rect x="27" y="36" width="2" height="20" fill={COLOR.accent} />
        </>
      )}
    </g>
  );
}

function Head({ hair = "short", hat = false }: { hair?: "short" | "long" | "bald" | "ponytail"; hat?: boolean }) {
  const neck = <rect x="24" y="30" width="8" height="6" fill={COLOR.skin} />;
  const head = (
    <ellipse cx="28" cy="22" rx="10" ry="11" fill={COLOR.skin} />
  );
  const nose = <circle cx="28" cy="24" r="0.8" fill={COLOR.outline} fillOpacity="0.4" />;
  const eyes = (
    <>
      <circle cx="24" cy="22" r="1.1" fill={COLOR.outline} />
      <circle cx="32" cy="22" r="1.1" fill={COLOR.outline} />
    </>
  );
  const mouth = <path d="M25 27 Q28 28.5 31 27" stroke={COLOR.outline} strokeWidth="0.7" fill="none" />;
  let hairEl = null;
  if (hair === "short") {
    hairEl = <path d="M18 18 Q20 12 28 12 Q36 12 38 18 L38 19 Q34 17 28 17 Q22 17 18 19 Z" fill={COLOR.hair} />;
  } else if (hair === "long") {
    hairEl = (
      <g>
        <path d="M17 22 Q17 11 28 11 Q39 11 39 22 L39 30 L35 30 L35 22 Q35 17 28 17 Q21 17 21 22 L21 30 L17 30 Z" fill={COLOR.hair} />
      </g>
    );
  } else if (hair === "bald") {
    hairEl = <ellipse cx="28" cy="14" rx="9" ry="2" fill={COLOR.hair} fillOpacity="0.4" />;
  } else if (hair === "ponytail") {
    hairEl = (
      <g>
        <path d="M18 19 Q20 12 28 12 Q36 12 38 19 L38 19 Q34 17 28 17 Q22 17 18 19 Z" fill={COLOR.hair} />
        <rect x="36" y="18" width="2" height="10" rx="1" fill={COLOR.hair} />
      </g>
    );
  }
  return (
    <>
      {hairEl}
      {hat || null}
      {head}
      {neck}
      {eyes}
      {nose}
      {mouth}
    </>
  );
}

function Accessory({ children }: { children: React.ReactNode }) {
  return <g>{children}</g>;
}

/**
 * The portrait for a role: the user's uploaded image when there is one,
 * the drawn portrait otherwise.
 *
 * An image that fails to load falls back to the drawn portrait rather
 * than leaving a broken-image icon in the crew strip.
 */
export function BotPortrait({ role, size = 56 }: Props) {
  const src = useAvatarUrl(role);
  const [broken, setBroken] = useState(false);

  useEffect(() => {
    setBroken(false);
  }, [src]);

  if (src && !broken) {
    return (
      <img
        src={src}
        alt=""
        width={size}
        height={size}
        onError={() => setBroken(true)}
        style={{
          width: size,
          height: size,
          borderRadius: "50%",
          objectFit: "cover",
          display: "block",
          background: "var(--card-hover, #1a1f1f)",
        }}
      />
    );
  }
  return <DrawnPortrait role={role} size={size} />;
}

function DrawnPortrait({ role, size = 56 }: Props) {
  switch (resolveRole(role)) {
    case "Chief of Staff":
      return (
        <Wrap size={size}>
          <Body />
          <Head hair="short" />
          <Accessory>
            {/* clipboard */}
            <rect x="34" y="38" width="12" height="14" rx="1.5" fill="#FFFFFF" />
            <rect x="36" y="35" width="8" height="3" rx="1" fill={COLOR.shirt} />
            <rect x="36" y="42" width="8" height="0.6" fill="#94A3B8" />
            <rect x="36" y="44" width="6" height="0.6" fill="#94A3B8" />
            <rect x="36" y="46" width="7" height="0.6" fill="#94A3B8" />
          </Accessory>
        </Wrap>
      );
    case "Writer":
      return (
        <Wrap size={size}>
          <Body suit={false} />
          <Head hair="long" />
          <Accessory>
            {/* rolled paper */}
            <rect x="36" y="40" width="12" height="9" rx="0.5" fill="#FFFFFF" />
            <rect x="38" y="38" width="9" height="3" rx="1" fill={COLOR.accent} />
            <line x1="48" y1="40" x2="48" y2="49" stroke={COLOR.accent} strokeWidth="0.7" />
          </Accessory>
        </Wrap>
      );
    case "Designer":
      return (
        <Wrap size={size}>
          <Body color={COLOR.violet} />
          <Head hair="short" />
          <Accessory>
            {/* paintbrush */}
            <rect x="40" y="38" width="3" height="14" rx="1" fill="#F4D35E" transform="rotate(20 41 45)" />
            <rect x="44" y="34" width="2" height="6" rx="1" fill={COLOR.accent2} transform="rotate(20 45 37)" />
            {/* color swatches */}
            <circle cx="14" cy="46" r="2" fill={COLOR.violet} />
            <circle cx="18" cy="50" r="1.5" fill={COLOR.accent} />
            <circle cx="22" cy="44" r="1.5" fill={COLOR.accent2} />
          </Accessory>
        </Wrap>
      );
    case "Engineer":
      return (
        <Wrap size={size}>
          <Body />
          <Head hair="short" />
          <Accessory>
            {/* code brackets on chest + wrench */}
            <rect x="20" y="40" width="14" height="10" rx="1.5" fill="#0F172A" />
            <text x="22" y="48" fontFamily="monospace" fontSize="6" fill={COLOR.accent2}>{`{}`}</text>
            {/* wrench */}
            <circle cx="40" cy="40" r="3" fill="#94A3B8" />
            <rect x="38" y="42" width="6" height="3" rx="1.5" fill="#94A3B8" />
          </Accessory>
        </Wrap>
      );
    case "Researcher":
      return (
        <Wrap size={size}>
          <Body />
          <Head hair="bald" />
          <Accessory>
            {/* monocle + magnifier */}
            <circle cx="32" cy="22" r="3" fill="none" stroke={COLOR.amber} strokeWidth="1.2" />
            <line x1="32" y1="25" x2="34" y2="27" stroke={COLOR.amber} strokeWidth="1.2" />
            {/* floating data */}
            <circle cx="14" cy="20" r="1.2" fill={COLOR.accent2} />
            <circle cx="11" cy="26" r="1" fill={COLOR.violet} />
            <circle cx="14" cy="32" r="0.8" fill={COLOR.amber} />
          </Accessory>
        </Wrap>
      );
    case "Finance":
      return (
        <Wrap size={size}>
          <Body color={COLOR.shirt} />
          <Head hair="short" />
          {/* glasses + chart */}
          <circle cx="24" cy="22" r="1.6" fill="none" stroke={COLOR.outline} strokeWidth="0.7" />
          <circle cx="32" cy="22" r="1.6" fill="none" stroke={COLOR.outline} strokeWidth="0.7" />
          <line x1="25.6" y1="22" x2="30.4" y2="22" stroke={COLOR.outline} strokeWidth="0.7" />
          <Accessory>
            <rect x="32" y="36" width="14" height="10" rx="1" fill="#0F172A" />
            <polyline points="33,44 37,40 41,42 45,38" stroke={COLOR.accent} strokeWidth="0.8" fill="none" />
          </Accessory>
        </Wrap>
      );
    case "Marketer":
      return (
        <Wrap size={size}>
          <Body color={COLOR.shirt} />
          <Head hair="ponytail" />
          <Accessory>
            {/* megaphone */}
            <path d="M30 40 L40 36 L40 50 L30 46 Z" fill={COLOR.accent} />
            <rect x="28" y="40" width="3" height="6" rx="1" fill="#94A3B8" />
            <circle cx="42" cy="42" r="1" fill="#FFFFFF" />
            <circle cx="44" cy="44" r="1" fill="#FFFFFF" />
            <circle cx="42" cy="46" r="1" fill="#FFFFFF" />
          </Accessory>
        </Wrap>
      );
    case "Integrator":
      return (
        <Wrap size={size}>
          <Body />
          <Head hair="short" />
          <Accessory>
            {/* puzzle pieces */}
            <rect x="32" y="38" width="8" height="8" rx="1" fill={COLOR.violet} />
            <rect x="40" y="38" width="8" height="8" rx="1" fill={COLOR.accent2} />
            <rect x="32" y="46" width="8" height="8" rx="1" fill={COLOR.amber} />
            <rect x="40" y="46" width="8" height="8" rx="1" fill={COLOR.accent} />
          </Accessory>
        </Wrap>
      );
    case "QA":
      return (
        <Wrap size={size}>
          <Body suit={false} />
          <Head hair="short" />
          <Accessory>
            {/* checklist */}
            <rect x="34" y="36" width="14" height="16" rx="1.5" fill="#FFFFFF" />
            <polyline points="36,42 38,44 41,40" stroke={COLOR.accent} strokeWidth="0.7" fill="none" />
            <line x1="42" y1="42" x2="46" y2="42" stroke="#94A3B8" strokeWidth="0.6" />
            <polyline points="36,48 38,50 41,46" stroke={COLOR.accent} strokeWidth="0.7" fill="none" />
            <line x1="42" y1="48" x2="46" y2="48" stroke="#94A3B8" strokeWidth="0.6" />
          </Accessory>
        </Wrap>
      );
    case "Ops":
      return (
        <Wrap size={size}>
          <Body color={COLOR.shirt} />
          <Head hair="bald" />
          <Accessory>
            {/* gear */}
            <g transform="translate(40 43)">
              <g fill="#94A3B8">
                {[0, 45, 90, 135, 180, 225, 270, 315].map((a, i) => (
                  <rect key={i} x="-1.5" y="-7" width="3" height="3" rx="0.5" transform={`rotate(${a})`} />
                ))}
              </g>
              <circle r="4.5" fill="#94A3B8" />
              <circle r="2" fill={COLOR.bg} />
            </g>
          </Accessory>
        </Wrap>
      );
    case "CEO":
      return (
        <Wrap size={size}>
          <Body />
          <Head hair="short" />
          <Accessory>
            {/* gold badge */}
            <path
              d="M28 36 L31.2 42.3 L38 43.1 L33.1 47.9 L34.2 54.7 L28 51.5 L21.8 54.7 L22.9 47.9 L18 43.1 L24.8 42.3 Z"
              fill={COLOR.amber}
            />
            <circle cx="28" cy="44.5" r="1.6" fill={COLOR.bg} fillOpacity="0.5" />
          </Accessory>
        </Wrap>
      );
    case "Sales":
      return (
        <Wrap size={size}>
          <Body color={COLOR.amber} />
          <Head hair="short" />
          <Accessory>
            {/* price tag */}
            <g transform="rotate(-18 36 42)">
              <path d="M30 36 L42 36 L46 40 L42 44 L30 44 Z" fill={COLOR.accent} />
              <circle cx="33" cy="40" r="1.4" fill={COLOR.bg} />
            </g>
          </Accessory>
        </Wrap>
      );
    case "Copywriter":
      return (
        <Wrap size={size}>
          <Body suit={false} />
          <Head hair="long" />
          <Accessory>
            {/* fountain pen + ink drop */}
            <g transform="rotate(38 38 42)">
              <rect x="36" y="34" width="3.4" height="16" rx="0.6" fill={COLOR.accent2} />
              <path d="M35.3 50 L37.7 50 L36.5 54 Z" fill="#E5C7A8" />
            </g>
            <circle cx="44" cy="47" r="2" fill={COLOR.accent2} fillOpacity="0.8" />
          </Accessory>
        </Wrap>
      );
    case "Report Writer":
      return (
        <Wrap size={size}>
          <Body />
          <Head hair="ponytail" />
          <Accessory>
            {/* sheet with a bar chart */}
            <rect x="30" y="36" width="18" height="17" rx="1.5" fill="#FFFFFF" />
            <rect x="33" y="44" width="3" height="6" fill={COLOR.accent} />
            <rect x="38" y="40" width="3" height="10" fill={COLOR.accent2} />
            <rect x="43" y="47" width="3" height="3" fill={COLOR.violet} />
          </Accessory>
        </Wrap>
      );
    case "Programmer":
      return (
        <Wrap size={size}>
          <Body />
          <Head hair="short" />
          <Accessory>
            {/* terminal window */}
            <rect x="28" y="37" width="20" height="14" rx="1.5" fill="#0F172A" />
            <rect x="28" y="37" width="20" height="3" rx="1.5" fill="#334155" />
            <text x="31" y="49" fontFamily="monospace" fontSize="6" fill={COLOR.accent}>{">_"}</text>
          </Accessory>
        </Wrap>
      );
    case "Reconciler":
      return (
        <Wrap size={size}>
          <Body />
          <Head hair="bald" />
          <Accessory>
            {/* balance scales */}
            <rect x="27" y="37" width="2" height="14" fill="#94A3B8" />
            <rect x="20" y="39" width="16" height="1.6" fill="#94A3B8" />
            <path d="M16 40 L20 48 L24 40 Z" fill={COLOR.accent} fillOpacity="0.9" />
            <path d="M32 40 L36 48 L40 40 Z" fill={COLOR.accent2} fillOpacity="0.9" />
            <rect x="24" y="51" width="8" height="2" rx="1" fill="#94A3B8" />
          </Accessory>
        </Wrap>
      );
    case "Categorizer":
      return (
        <Wrap size={size}>
          <Body suit={false} />
          <Head hair="ponytail" />
          <Accessory>
            {/* three labelled tags */}
            <rect x="18" y="38" width="9" height="6" rx="1" fill={COLOR.accent} />
            <rect x="29" y="38" width="9" height="6" rx="1" fill={COLOR.violet} />
            <rect x="23" y="46" width="9" height="6" rx="1" fill={COLOR.accent2} />
            <circle cx="21" cy="41" r="0.9" fill={COLOR.bg} />
            <circle cx="32" cy="41" r="0.9" fill={COLOR.bg} />
            <circle cx="26" cy="49" r="0.9" fill={COLOR.bg} />
          </Accessory>
        </Wrap>
      );
    default:
      return (
        <Wrap size={size}>
          <Body />
          <Head hair="short" />
        </Wrap>
      );
  }
}
