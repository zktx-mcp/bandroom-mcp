// Tags and memos in the studio: tag the selected bars, read and write the memos
// under each tag, and see which strip on the lanes a memo belongs to. Every edit
// goes to the server as the person; the rules live in Python.

import { change, isLive, studio, trackColorOf } from "./app.js";

const $ = (id) => document.getElementById(id);
const expanded = new Set(); // tags whose memos are shown whole, by revision (as studio.focusTag and studio.hoverTag)

const act = (path, body, done) => change(path, body, "tags", done);

// --- drafts --------------------------------------------------------------------
// What the person is writing: a memo (editing) or a tag's new name (renaming). A draft is kept here, not in the
// page, and owns its field, made once: a redraw puts that same field back with its text and cursor, and keeps the
// focus on it. A draft stays until the server accepts it, so a refused one can be corrected and sent again. Each has
// kind ("memo" or "name"), text, request(text) (what to send, or null when there is nothing to send), fresh (just
// opened: gets the focus) and sending (while it is sent).
// A draft follows its tag by the tag's revision (the change that made the tag), not by its name, so a rename by the
// person or the AI keeps it; it is sent by that revision too, and the server finds the tag inside the write.
let editing = null; // a memo: {created, memo} to change one, {created, reply: true} for a new one
let renaming = null; // a tag's name: {created}
const tagNamed = (created) => studio.song?.tags?.find((t) => t.created_at_revision === created && isLive(t))?.tag ?? null;
const draftOn = (draft, tag) => draft?.created === tag.created_at_revision;

function openDraft(draft) {
  draft.fresh = true;
  if (draft.kind === "name") renaming = draft;
  else editing = draft;
  render();
}

function closeDraft(draft) {
  if (editing === draft) editing = null;
  if (renaming === draft) renaming = null;
  render();
}

async function submit(draft) {
  if (draft.sending) return;
  const request = draft.request(draft.text);
  if (!request) return closeDraft(draft);
  draft.sending = true;
  render();
  await act(request.path, request.body, () => {
    if (editing === draft) editing = null;
    if (renaming === draft) renaming = null;
  });
  draft.sending = false;
  render();
}

// The draft's field, made the first time it is shown. Esc closes the draft; Enter sends a name, Cmd/Ctrl+Enter a memo.
function draftField(draft, make) {
  if (!draft.field) {
    const field = make();
    field.value = draft.text;
    field.addEventListener("click", (e) => e.stopPropagation());
    field.addEventListener("input", () => (draft.text = field.value));
    field.addEventListener("keydown", (e) => {
      if (e.isComposing) return; // the key finishes a character being composed (by an input method)
      if (e.key === "Escape") closeDraft(draft);
      if (e.key === "Enter" && (field.tagName === "INPUT" || e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        submit(draft);
      }
    });
    draft.field = field;
  }
  draft.field.readOnly = !!draft.sending;
  return draft.field;
}

// Memo text with each #name the server found turned into a link to that tag, spelled as the memo wrote it
// (`written_as` when that differs from the tag's name); a deleted tag is dimmed.
// `at` counts characters (code points), so the text is cut by characters too.
function memoText(text, mentions) {
  const chars = Array.from(text);
  const marks = (mentions || []).flatMap((m) => m.at.map((at) => ({ at, m }))).filter(({ at }) => at < chars.length).sort((a, b) => a.at - b.at);
  const out = document.createElement("div");
  out.className = "memo-text";
  let pos = 0;
  for (const { at, m } of marks) {
    out.append(chars.slice(pos, at).join(""));
    const link = document.createElement("span");
    link.className = "mention" + (m.deleted ? " gone" : "");
    link.textContent = `#${m.written_as ?? m.tag}`;
    link.title = m.deleted ? "This tag was deleted" : "Show this tag";
    const mentioned = m.created_at_revision ?? null; // the server's: the tag the mention names
    link.addEventListener("mouseenter", () => hover(mentioned));
    link.addEventListener("mouseleave", () => hover(null));
    link.addEventListener("click", (e) => {
      e.stopPropagation();
      if (!m.deleted && mentioned != null) pick(mentioned);
    });
    out.append(link);
    pos = at + 1 + Array.from(m.written_as ?? m.tag).length;
  }
  out.append(chars.slice(pos).join(""));
  return out;
}

// The first line of a memo, with the mentions that fall in it.
function firstLine(memo) {
  const line = memo.text.split("\n")[0];
  return memoText(line, memo.mentions?.map((m) => ({ ...m, at: m.at.filter((at) => at < Array.from(line).length) })));
}

// A card's data-created is its tag's revision, as a string.
function hover(created) {
  if (studio.hoverTag === created) return;
  studio.hoverTag = created;
  for (const card of document.querySelectorAll(".tag-card")) card.classList.toggle("lit", [created, studio.focusTag].includes(Number(card.dataset.created)));
  studio.redraw();
}

function pick(created) {
  studio.focusTag = studio.focusTag === created ? null : created;
  if (studio.focusTag != null) expanded.add(created);
  render();
  studio.redraw();
  const card = document.querySelector(`.tag-card[data-created="${created}"]`);
  card?.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

function button(label, title, onClick) {
  const b = document.createElement("button");
  b.type = "button";
  b.textContent = label;
  b.title = title;
  b.addEventListener("click", (e) => {
    e.stopPropagation();
    onClick();
  });
  return b;
}

function editor(draft, placeholder) {
  const box = document.createElement("div");
  box.className = "memo-editor";
  const area = draftField(draft, () => {
    const made = document.createElement("textarea");
    made.rows = Math.min(8, Math.max(2, draft.text.split("\n").length + 1));
    return made;
  });
  area.placeholder = placeholder;
  const save = button(draft.sending ? "Saving…" : "Save", "Save (Cmd/Ctrl+Enter)", () => submit(draft));
  save.disabled = !!draft.sending;
  box.append(area, save, button("Cancel", "Cancel (Esc)", () => closeDraft(draft)));
  return box;
}

// A memo draft: a change to memo `memo`, or a new memo under the tag made at revision `created`.
function memoDraft(created, memo) {
  const request = (text) => ({ path: "/api/memos/write", body: { tag: created, ...(memo ? { memo: memo.memo } : {}), text } });
  return memo ? { kind: "memo", created, memo: memo.memo, text: memo.text, request } : { kind: "memo", created, reply: true, text: "", request };
}

const isEditing = (tag, memo) => draftOn(editing, tag) && (memo ? editing.memo === memo.memo : editing.reply);

function memoView(tag, memo) {
  const row = document.createElement("div");
  row.className = "memo" + (memo.deleted ? " gone" : "");
  const head = document.createElement("div");
  head.className = "memo-head";
  head.textContent = `${memo.author === "human" ? "you" : memo.author}${memo.status ? " · " + memo.status : ""}`;
  if (!tag.deleted) {
    if (memo.deleted) {
      head.append(button("Restore", "Bring this memo back", () => act("/api/memos/restore", { tag: tag.created_at_revision, memo: memo.memo })));
    } else {
      head.append(
        button("Edit", "Change this memo", () => openDraft(memoDraft(tag.created_at_revision, memo))),
        button("Delete", "Delete this memo (it can be restored)", () => act("/api/memos/delete", { tag: tag.created_at_revision, memo: memo.memo })),
      );
    }
  }
  row.append(head);
  if (isEditing(tag, memo)) {
    row.append(editor(editing, ""));
  } else {
    row.append(expanded.has(tag.created_at_revision) ? memoText(memo.text, memo.mentions) : firstLine(memo));
  }
  return row;
}

// A rename draft: the new name of the tag made at revision `created`. The same name, or none, sends nothing.
function renameDraft(created, name) {
  const request = (text) => {
    const tag = tagNamed(created);
    const next = text.trim();
    if (!next || next === tag) return null;
    return { path: "/api/tags/set", body: { tag: created, new_name: next } };
  };
  return { kind: "name", created, text: name, request };
}

function tagName(tag) {
  if (draftOn(renaming, tag)) {
    return draftField(renaming, () => {
      const made = document.createElement("input");
      made.className = "tag-rename";
      made.title = "Enter to rename, Esc to keep the name";
      return made;
    });
  }
  const name = document.createElement("span");
  name.className = "tag-name";
  name.textContent = `#${tag.tag}`;
  return name;
}

function tagCard(tag) {
  const card = document.createElement("div");
  card.className = "tag-card" + (tag.deleted ? " gone" : "") + (studio.focusTag === tag.created_at_revision ? " lit" : "");
  card.dataset.created = tag.created_at_revision;
  const at = tag.location;
  const where = !at ? "whole song" : at.missing ? "no longer in the song" : at.labels.join(", ");
  const head = document.createElement("div");
  head.className = "tag-head";
  const locationLabel = document.createElement("span");
  locationLabel.className = "hint fits";
  locationLabel.textContent = locationLabel.title = `${where} · ${tag.author === "human" ? "you" : tag.author}`;
  head.append(tagName(tag), locationLabel);
  if (tag.deleted) {
    head.append(button("Restore", "Bring this tag back with its memos", () => act("/api/tags/restore", { tag: tag.created_at_revision })));
  } else {
    head.append(
      button("Rename", "Rename this tag", () => openDraft(renameDraft(tag.created_at_revision, tag.tag))),
      button("Delete", "Delete this tag and its memos (it can be restored)", () => act("/api/tags/delete", { tag: tag.created_at_revision })),
    );
  }
  card.append(head);
  const shown = shownMemos(tag);
  const writing = draftOn(editing, tag);
  const open = expanded.has(tag.created_at_revision) || writing; // a card with an editor in it stays open
  for (const memo of open ? shown : shown.slice(0, 1)) card.append(memoView(tag, memo));
  if (!open && shown.length > 1) {
    const more = document.createElement("div");
    more.className = "hint";
    more.textContent = `${shown.length - 1} more`;
    card.append(more);
  }
  if (!tag.deleted && open) {
    if (isEditing(tag, null)) {
      const placeholder = `Write a memo or a reply. #name points at a tag, @${studio.song.main_agent} calls the AI.`;
      card.append(editor(editing, placeholder));
    } else {
      card.append(button(shown.length ? "Reply" : "Write a memo", "Write under this tag", () => openDraft(memoDraft(tag.created_at_revision, null))));
    }
  }
  card.addEventListener("click", () => {
    if (expanded.has(tag.created_at_revision) && studio.focusTag === tag.created_at_revision) expanded.delete(tag.created_at_revision);
    else expanded.add(tag.created_at_revision);
    studio.focusTag = expanded.has(tag.created_at_revision) ? tag.created_at_revision : null;
    render();
    studio.redraw();
  });
  card.addEventListener("mouseenter", () => hover(tag.created_at_revision));
  card.addEventListener("mouseleave", () => hover(null));
  return card;
}

const showDeleted = () => $("memos-deleted").checked;
// A tag or memo shown, as the server shows it with or without the deleted ones (as get_tags does).
const shownNow = (item) => (showDeleted() ? item.shown_with_deleted : isLive(item));
const shownMemos = (tag) => tag.memos.filter(shownNow);

// Memos are grouped under the track the tag is on (its first track), in track order; tags on every track or on the
// whole song come last. A draft being typed keeps its cursor across the redraw.
function render() {
  const song = studio.song;
  const list = $("memo-list");
  if (!song) return;
  const typingIn = [editing, renaming].find((draft) => draft?.field && draft.field === document.activeElement);
  // Whose each tag is comes from the server, as get_tags filters by author (with or without the deleted memos shown):
  // the authors offered are those of the tags shown, and one no longer among them falls back to everyone.
  const shownTags = (song.tags || []).filter(shownNow);
  const whose = (t) => (showDeleted() ? t.authors_with_deleted : t.authors);
  const authors = [...new Set(shownTags.flatMap(whose))].sort();
  const pickAuthor = $("memos-author");
  const chosen = authors.includes(pickAuthor.value) ? pickAuthor.value : "";
  pickAuthor.replaceChildren(new Option("everyone", ""), ...authors.map((a) => new Option(a === "human" ? "you" : a, a, false, a === chosen)));
  const tags = shownTags.filter((t) => !chosen || whose(t).includes(chosen));
  const live = (song.tags || []).filter(isLive).length;
  $("memos-count").textContent = live ? `${live} tag${live === 1 ? "" : "s"}` : "Select bars on the tracks, then Tag";
  const all = (song.tags || []).length && song.tags.every((t) => expanded.has(t.created_at_revision));
  $("memos-collapse").textContent = all ? "Collapse all" : "Expand all";
  const groups = new Map(song.tracks.map((t) => [t.id, []])); // a tag joins its first track by id, whatever its name
  const rest = [];
  for (const tag of tags) {
    const first = tag.location?.track_ids?.[0];
    (first != null && groups.has(first) ? groups.get(first) : rest).push(tag);
  }
  const blocks = [];
  for (const t of song.tracks) {
    const members = groups.get(t.id);
    if (!members.length) continue;
    blocks.push(group(t.track, trackColorOf(t.id), members));
  }
  if (rest.length) blocks.push(group("Every track and the whole song", trackColorOf(null), rest));
  list.replaceChildren(...blocks);
  // The field being typed in keeps the focus (taking it out of the page took it away); one just opened gets it.
  const fresh = [editing, renaming].find((draft) => draft?.fresh && draft.field?.isConnected);
  if (typingIn?.field.isConnected) typingIn.field.focus();
  else if (fresh) {
    fresh.field.focus();
    if (fresh.kind === "name") fresh.field.select();
  }
  if (fresh) fresh.fresh = false;
}

function group(title, color, tags) {
  const box = document.createElement("div");
  box.className = "memo-group";
  box.style.borderLeftColor = color;
  const head = document.createElement("div");
  head.className = "memo-group-title fits";
  head.textContent = head.title = title;
  box.append(head, ...tags.map(tagCard));
  return box;
}

function setListShown(shown) {
  $("memo-list").hidden = !shown;
  $("memos-hide").textContent = shown ? "Hide" : "Show";
}

$("selection-tag").addEventListener("click", () => {
  const chosen = studio.selection();
  if (!chosen) return;
  act("/api/tags/create", { tracks: chosen.tracks, from_bar: chosen.from_bar, to_bar: chosen.to_bar }, (made) => {
    expanded.add(made.created_at_revision);
    studio.focusTag = made.created_at_revision;
    editing = { ...memoDraft(made.created_at_revision, null), fresh: true }; // write the first memo right away
    setListShown(true);
  });
});

$("memos-hide").addEventListener("click", () => setListShown($("memo-list").hidden));
$("memos-collapse").addEventListener("click", () => {
  const tags = studio.song?.tags || [];
  const all = tags.length && tags.every((t) => expanded.has(t.created_at_revision));
  expanded.clear();
  if (!all) for (const t of tags) expanded.add(t.created_at_revision);
  render();
});
$("memos-author").addEventListener("change", render);
$("memos-deleted").addEventListener("change", render);
document.addEventListener("tag-picked", (e) => pick(e.detail));
document.addEventListener("song", () => {
  if (studio.focusTag != null && !(studio.song.tags || []).some((t) => t.created_at_revision === studio.focusTag)) studio.focusTag = null;
  if (editing && !tagNamed(editing.created)) editing = null; // its tag was deleted
  if (renaming && !tagNamed(renaming.created)) renaming = null;
  render();
});
if (studio.song) render(); // the first song loaded before this script
