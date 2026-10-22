import React, { useRef, useState } from "react";
import { BotPortrait } from "../BotPortrait";
import { useAvatars } from "../lib/avatars";
import { PORTRAIT_KEYS, resolveRole } from "../roles";

/**
 * The portrait picker.
 *
 * A portrait is stored under a PORTRAIT KEY -- the name the product
 * draws the role by. Both surfaces share that key: the v2 Bots
 * ("Finance") and the legacy crew ("CFO") are the same job, so one
 * upload changes it everywhere it appears.
 */
/**
 * A portrait that uploads a replacement when clicked.
 *
 * Used on a Bot's own card, so the obvious thing to do with a portrait
 * is to click it and give it a face.
 */
export function AvatarUploadButton({
  name,
  size = 56,
  className = "",
}: {
  name: string;
  size?: number;
  className?: string;
}) {
  const { upload, busy, error } = useAvatars();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const key = resolveRole(name);

  const onFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const ok = ["image/png", "image/jpeg", "image/gif", "image/webp"].includes(
      file.type,
    );
    if (!ok) return;
    upload(key, file).catch(() => {});
  };

  return (
    <span className={`relative inline-block group ${className}`}>
      <button
        type="button"
        onClick={() => inputRef.current?.click()}
        disabled={busy === key}
        title="Upload a picture for this role"
        className="block rounded-full transition-transform group-hover:scale-105 disabled:opacity-60"
      >
        <BotPortrait role={name} size={size} />
      </button>
      <span
        className="absolute inset-0 rounded-full flex items-center justify-center text-[10px] font-semibold text-white opacity-0 group-hover:opacity-100 transition-opacity pointer-events-none"
        style={{ background: "rgba(0,0,0,0.55)" }}
      >
        {busy === key ? "…" : "Edit"}
      </span>
      {error && (
        <span className="absolute top-full left-0 mt-1 text-[10px] text-danger whitespace-nowrap">
          {error}
        </span>
      )}
      <input
        ref={inputRef}
        type="file"
        accept="image/png,image/jpeg,image/gif,image/webp"
        className="hidden"
        onChange={onFile}
      />
    </span>
  );
}

export function PortraitGrid({ keys }: { keys?: string[] }) {
  const { urls, upload, remove, busy, error } = useAvatars();
  const list = keys && keys.length ? keys : PORTRAIT_KEYS;

  return (
    <section className="rounded-2xl border border-[var(--border)] bg-card p-5">
      <div className="mb-1 text-text-muted text-xs uppercase tracking-widest">
        Portraits
      </div>
      <h2 className="text-lg font-semibold tracking-tight">Make them yours</h2>
      <p className="text-xs text-text-muted mt-1 mb-4 max-w-2xl">
        Upload a picture for any role and it replaces the drawn portrait
        everywhere it appears -- the team list, a job's crew, the
        conversation. PNG, JPEG, GIF or WebP. Without an upload, every
        role keeps the portrait the product draws for it.
      </p>

      {error && (
        <div className="mb-3 text-danger text-xs break-words">{error}</div>
      )}

      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3">
        {list.map((key) => (
          <PortraitTile
            key={key}
            portraitKey={key}
            hasCustom={!!urls[resolveRole(key)]}
            busy={busy === key}
            onUpload={(file) => upload(key, file)}
            onRemove={() => remove(key)}          />
        ))}
      </div>
    </section>
  );
}

function PortraitTile({
  portraitKey,
  hasCustom,
  busy,
  onUpload,
  onRemove,
}: {
  portraitKey: string;
  hasCustom: boolean;
  busy: boolean;
  onUpload: (file: File) => Promise<void>;
  onRemove: () => Promise<void>;
}) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);

  const pick = () => inputRef.current?.click();

  const onFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = ""; // allow re-picking the same file
    if (!file) return;
    setLocalError(null);
    const ok = ["image/png", "image/jpeg", "image/gif", "image/webp"].includes(
      file.type,
    );
    if (!ok) {
      setLocalError("Use a PNG, JPEG, GIF or WebP image.");
      return;
    }
    onUpload(file).catch(() => {});
  };

  return (
    <div className="rounded-xl border border-[var(--border)] bg-card-hover/40 p-3 flex flex-col items-center gap-2 text-center">
      <div className="relative">
        <BotPortrait role={portraitKey} size={52} />
        {hasCustom && (
          <span
            className="absolute -bottom-1 -right-1 w-3.5 h-3.5 rounded-full bg-accent ring-2 ring-[var(--border)]"
            title="Custom portrait"
          />
        )}
      </div>
      <div className="text-xs font-medium truncate w-full" title={portraitKey}>
        {portraitKey}
      </div>
      <div className="flex items-center gap-1.5">
        <button
          onClick={pick}
          disabled={busy}
          className="text-[11px] px-2 py-1 rounded-md border border-[var(--border)] text-text-muted hover:text-text hover:border-accent/40 transition-colors disabled:opacity-50"
        >
          {busy ? "Uploading…" : hasCustom ? "Replace" : "Upload"}
        </button>
        {hasCustom && (
          <button
            onClick={() => onRemove()}
            disabled={busy}
            className="text-[11px] px-2 py-1 rounded-md text-text-dim hover:text-text transition-colors disabled:opacity-50"
            title="Use the drawn portrait again"
          >
            Reset
          </button>
        )}
      </div>
      {localError && <div className="text-[10px] text-danger">{localError}</div>}
      <input
        ref={inputRef}
        type="file"
        accept="image/png,image/jpeg,image/gif,image/webp"
        className="hidden"
        onChange={onFile}
      />
    </div>
  );
}
