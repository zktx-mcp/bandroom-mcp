// Tags and memos in the studio: tag the selected bars, read and write the memos
// under each tag, and see which strip on the lanes a memo belongs to. Every edit
// goes to the server as the person; the rules live in Python.

import { change, isLive, offer, showError, studio, trackColorOf } from "./app.js";

const $ = (id) => document.getElementById(id);
const expanded = new Set(); // tags whose memos are shown whole, by revision (as studio.focusTag and studio.hoverTag)

// Each write names the project of the song shown, which everything here is of; the server refuses it when it has
// another project open.
const act = (path, body, done, label) => change(path, { ...body, project: studio.song.project }, "tags", done, label);

// The project of the song shown is the one the server serves (app.js ``studio.isCurrent``). Everything here is of that
// song's project, kept and sent by a tag's revision, which means nothing in another one: from when the server names
// another project until its song is read, the memo pad shows none of the old song's tags and takes nothing from it
// (``render``, Expand all; app.js picks no tag on the lanes and makes or clears no selection from the old song, and
// lets the old project's selection go), and what it kept is let go once (``forgetProject``). A server replaced between
// its last answer and a write refuses the write: it names the project of the song shown (``act``).
const current = () => studio.isCurrent(studio.song?.project);

// --- drafts --------------------------------------------------------------------
// What the person is writing: a memo (editing), a tag's new name (renaming) or a new tag (creating). A draft is kept
// here, not in the page, and owns its fields, each made once: a redraw puts that same field back with its text and
// cursor, and keeps the focus on it. A draft stays until the server accepts it, so a refused one can be corrected and
// sent again. Each has kind ("memo", "name" or "tag"), its text (``text``, or ``name`` and ``body`` for a new tag, each
// {text, field}), request(draft) (what to send, or null when there is nothing to send), fresh (just opened: gets the
// focus) and sending (while it is sent).
// A draft follows its tag by the tag's revision (the change that made the tag), not by its name, so a rename by the
// person or the AI keeps it; it is sent by that revision too, and the server finds the tag inside the write.
// A memo (a change or a reply) and a name are each written in one draft at a time. One that holds what the person wrote
// (its text is no longer the one it opened with, all of it deleted included) or that was sent is not replaced by
// opening another of its kind: it is brought back to the person as it is, with its text and cursor, and stays listed
// whatever the filters, until it is saved or cancelled.
// What a memo or name draft writes to (its tag, and the memo a change is of) can be deleted meanwhile, by the person or
// the AI. A draft that holds what the person wrote, or was sent, stays as it is, with its tag listed as the song has it
// now, to be copied or cancelled; it is not sent while that is deleted, and the note under it says why, until a restore
// brings it back (``deletedWhy``). One opened and left as it opened closes. Another work or project closes every draft
// (``forgetProject``).
let editing = null; // a memo: {created, memo} to change one, {created, reply: true} for a new one
let renaming = null; // a tag's name: {created}
let creating = null; // a new tag on the selected bars (``tagDraft``)
// The tag made at revision `created`, as the song shown has it: deleted ones too (the song gives every tag).
const tagMade = (created) => studio.song?.tags?.find((t) => t.created_at_revision === created) ?? null;
const draftOn = (draft, tag) => draft?.created === tag.created_at_revision;
const drafts = () => [creating, editing, renaming].filter(Boolean);
const partsOf = (draft) => draft.parts ?? [draft]; // the {text, field} a draft is written in
// A tag name as typed: white space at either end does not count (as the server finds names).
const typedName = (text) => text.trim();

// Whether a draft holds what the person wrote, or was sent: another opened in its place would lose it.
const holds = (draft) => !!draft && (!!draft.sending || draft.text !== draft.start);

// Why a memo or name draft cannot be sent: what it writes to is deleted (its tag, or the memo a change is of). Null for
// a new tag's draft, and while that is in the song.
function deletedWhy(draft) {
  if (draft.kind === "tag") return null;
  const tag = tagMade(draft.created);
  if (!tag || !isLive(tag)) return "This tag was deleted. Restore it to save what you wrote here, or copy the text and cancel.";
  const memo = draft.memo == null ? null : tag.memos.find((m) => m.memo === draft.memo);
  if (memo && !isLive(memo)) return "This memo was deleted. Restore it to save what you wrote here, or copy the text and cancel.";
  return null;
}

// Whether a memo or name draft stays when the song is read again: while its tag is in the song, one that holds what
// the person wrote stays, and one left as it opened stays only while what it writes to is not deleted.
const stays = (draft) => !!tagMade(draft.created) && (holds(draft) || !deletedWhy(draft));

// The note under a draft that says why it cannot be saved now.
function draftNote(why) {
  const note = document.createElement("div");
  note.className = "draft-note";
  note.textContent = why;
  return note;
}

function openDraft(draft) {
  const open = draft.kind === "name" ? renaming : editing;
  if (holds(open)) {
    open.fresh = "kept"; // focused again, where its cursor was
    return render();
  }
  draft.fresh = true;
  draft.start = draft.text;
  if (draft.kind === "name") renaming = draft;
  else editing = draft;
  render();
}

// A tag or memo listed: as the filters show it, or because a draft is open on it.
const drafting = (tag) => draftOn(editing, tag) || draftOn(renaming, tag);

function closeDraft(draft) {
  if (draft.kind === "tag" && draft.sending) return; // a new tag already sent cannot be called back: its answer decides
  if (editing === draft) editing = null;
  if (renaming === draft) renaming = null;
  if (creating === draft) creating = null;
  render();
}

async function submit(draft) {
  if (draft.sending || draft.held?.() || deletedWhy(draft)) return; // kept as typed; the note under it says why
  const request = draft.request(draft);
  if (!request) return closeDraft(draft);
  if (studio.readiness()) return; // kept as typed; its Save says why it cannot be sent now (Cmd/Ctrl+Enter as Save)
  draft.sending = true;
  render();
  const refused = await act(request.path, request.body, (made) => {
    if (editing === draft) editing = null;
    if (renaming === draft) renaming = null;
    draft.saved?.(made);
  }, draft.label);
  draft.sending = false;
  if (refused) draft.failed?.(refused);
  render();
}

// A field of a draft (``part``: the draft itself, or one of its parts), made the first time it is shown. Esc closes
// the draft. Enter sends a new name, Cmd/Ctrl+Enter a memo or a new tag (from either of its fields).
function draftField(draft, make, part = draft) {
  if (!part.field) {
    const field = make();
    field.value = part.text;
    field.addEventListener("click", (e) => e.stopPropagation());
    field.addEventListener("input", () => (part.text = field.value));
    field.addEventListener("keydown", (e) => {
      if (e.isComposing) return; // the key finishes a character being composed (by an input method)
      if (e.key === "Escape") closeDraft(draft);
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey || (field.tagName === "INPUT" && draft.kind === "name"))) {
        e.preventDefault();
        submit(draft);
      }
    });
    part.field = field;
  }
  part.field.readOnly = !!draft.sending;
  return part.field;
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

// A button that sends a change at once (Delete, Restore): offered only while the song shown can be worked on (app.js
// ``studio.readiness``), else off with why. Opening a draft (Edit, Rename, Reply) stays: typing waits for nobody, and
// its Save says why it cannot be sent (``draftActions``). The pad is drawn again when the readiness changes.
const sends = (b) => {
  offer(b, studio.readiness());
  return b;
};

// A memo's text field (``part``: where the draft keeps that text).
function memoArea(draft, placeholder, part = draft) {
  const area = draftField(draft, () => {
    const made = document.createElement("textarea");
    made.rows = Math.min(8, Math.max(2, part.text.split("\n").length + 1));
    return made;
  }, part);
  area.placeholder = placeholder;
  return area;
}

// A draft's Save, the main action, and Cancel, side by side.
function draftActions(draft) {
  const row = document.createElement("div");
  row.className = "draft-actions";
  const save = button(draft.sending ? "Saving…" : "Save", draft.saveTitle ?? "Save (Cmd/Ctrl+Enter)", () => submit(draft));
  save.className = "primary";
  offer(save, studio.readiness() ?? deletedWhy(draft)); // the draft stays as typed until it can be sent
  if (draft.sending || draft.held?.()) save.disabled = true; // "Saving…", or the note under it says why
  const cancel = button("Cancel", draft.cancelTitle ?? "Cancel (Esc)", () => closeDraft(draft));
  cancel.disabled = draft.kind === "tag" && !!draft.sending;
  row.append(save, cancel);
  return row;
}

// A memo's text field with Save and Cancel, and why it cannot be saved while what it writes to is deleted.
function editor(draft, placeholder) {
  const box = document.createElement("div");
  box.className = "memo-editor";
  box.append(memoArea(draft, placeholder));
  const why = deletedWhy(draft);
  if (why) box.append(draftNote(why));
  box.append(draftActions(draft));
  return box;
}

// A memo draft: a change to memo `memo`, or a new memo under the tag made at revision `created`.
function memoDraft(created, memo) {
  const request = ({ text }) => ({ path: "/api/memos/write", body: { tag: created, ...(memo ? { memo: memo.memo } : {}), text } });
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
      head.append(sends(button("Restore", "Bring this memo back", () => act("/api/memos/restore", { tag: tag.created_at_revision, memo: memo.memo }))));
    } else {
      head.append(
        button("Edit", "Change this memo", () => openDraft(memoDraft(tag.created_at_revision, memo))),
        sends(button("Delete", "Delete this memo (it can be restored)", () => act("/api/memos/delete", { tag: tag.created_at_revision, memo: memo.memo }))),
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
  const request = ({ text }) => {
    const tag = tagMade(created)?.tag;
    const next = typedName(text);
    if (!next || next === tag) return null;
    return { path: "/api/tags/set", body: { tag: created, new_name: next } };
  };
  return { kind: "name", created, text: name, request };
}

function tagName(tag) {
  if (draftOn(renaming, tag)) {
    const field = draftField(renaming, () => {
      const made = document.createElement("input");
      made.className = "tag-rename";
      return made;
    });
    // Enter sends it: while it cannot be sent, the field says why, and keeps what is typed
    field.title = studio.readiness() ?? deletedWhy(renaming) ?? "Enter to rename, Esc to keep the name";
    return field;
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
    head.append(sends(button("Restore", "Bring this tag back with its memos", () => act("/api/tags/restore", { tag: tag.created_at_revision }))));
  } else {
    head.append(
      button("Rename", "Rename this tag", () => openDraft(renameDraft(tag.created_at_revision, tag.tag))),
      sends(button("Delete", "Delete this tag and its memos (it can be restored)", () => act("/api/tags/delete", { tag: tag.created_at_revision }))),
    );
  }
  card.append(head);
  const renameWhy = draftOn(renaming, tag) ? deletedWhy(renaming) : null;
  if (renameWhy) card.append(draftNote(renameWhy));
  const shown = tag.memos.filter((memo) => shownNow(memo) || isEditing(tag, memo));
  const writing = draftOn(editing, tag);
  const open = expanded.has(tag.created_at_revision) || writing; // a card with an editor in it stays open
  for (const memo of open ? shown : shown.slice(0, 1)) card.append(memoView(tag, memo));
  if (!open && shown.length > 1) {
    const more = document.createElement("div");
    more.className = "hint";
    more.textContent = `${shown.length - 1} more`;
    card.append(more);
  }
  // a new memo being written stays under its tag after the tag is deleted; a deleted tag offers no new one
  if (open && isEditing(tag, null)) {
    const placeholder = `Write a memo or a reply. #name points at a tag, @${studio.song.main_agent} calls the AI.`;
    card.append(editor(editing, placeholder));
  } else if (open && !tag.deleted) {
    card.append(button(shown.length ? "Reply" : "Write a memo", "Write under this tag", () => openDraft(memoDraft(tag.created_at_revision, null))));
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

// --- a new tag on the selected bars -----------------------------------------------
// Selecting bars (a Shift gesture) opens a draft for a new tag on them, shown as a new memo: its title, which is the
// tag's #name, and its text, the tag's first memo, each optional. Nothing is kept until Save (or Cmd/Ctrl+Enter): a
// title alone makes a tag of that name, a text alone a tag named after its track and section, both one tag with its
// memo, neither nothing. The selection itself stays for the conversation whether the draft is saved or not.
// The draft is placed where the server describes the selection now (``target``: track ids and song bars; ``where``: its
// labels). Selecting again moves it there with what is typed.
// When the selection changes or goes without the person selecting (read again with the song: a track deleted, the
// song shortened, the selection cleared), the draft does not follow: an empty one closes, one with text waits, kept,
// until the person selects bars for it again or cancels it (``moved``).
// While what the server holds is not settled (a change of the selection not answered yet, or an answer that failed:
// app.js ``state``), the draft waits and cannot be saved.
// Once sent, the draft and its answer keep the place it was sent for; a selection made meanwhile gets a draft of its
// own when that answer has come. A draft let go with its project (``forgetProject``) is dropped, sent or not, and its
// answer changes nothing in the memo pad.
// What a draft saved (``result``) is told until the person moves on: its card is scrolled into view once when the list
// shows it, and while the filters leave it out the count line says so.

let described = null; // the selection as the server last described it (app.js "selection" events)
let selectionState = "known"; // "known", "changing" or "unknown" (app.js)
let result = null; // the tag a draft saved: {created, scrolled}, until the person saves again, selects bars or changes
// the filters

const sameBars = (target, selection) =>
  !!selection && selection.from_bar === target.from_bar && selection.to_bar === target.to_bar &&
  selection.track_ids.length === target.tracks.length && selection.track_ids.every((id, i) => id === target.tracks[i]);
const isEmpty = (draft) => !typedName(draft.name.text) && !draft.body.text.trim();

function placeAt(draft, selection) {
  draft.target = { tracks: selection.track_ids, from_bar: selection.from_bar, to_bar: selection.to_bar };
  draft.where = selection.labels.join(", ");
  draft.moved = false;
}

function tagDraft(selection) {
  const draft = {
    kind: "tag", name: { text: "" }, body: { text: "" }, fresh: true, label: "Tag",
    saveTitle: "Save the tag (Cmd/Ctrl+Enter)", cancelTitle: "Discard this draft; the selection stays (Esc)",
    held: () => draft.moved || selectionState !== "known",
    request: () => {
      const name = typedName(draft.name.text);
      const text = draft.body.text;
      if (!name && !text.trim()) return null;
      return { path: "/api/tags/create", body: { ...draft.target, ...(name ? { tag: name } : {}), ...(text.trim() ? { text } : {}) } };
    },
    saved: (made) => {
      if (draft.dropped) return;
      expanded.add(made.created_at_revision);
      studio.focusTag = made.created_at_revision;
      result = { created: made.created_at_revision, scrolled: false };
      if (creating !== draft) return;
      creating = draft.reselected && described ? tagDraft(described) : null;
    },
    failed: (reason) => {
      if (draft.dropped || creating !== draft) return;
      draft.focusPart = reason.where === "tag" ? draft.name : draft.body; // where the server says to correct it
      draft.fresh = true;
      follow();
    },
  };
  draft.parts = [draft.name, draft.body];
  draft.focusPart = draft.body;
  placeAt(draft, selection);
  return draft;
}

// The person selected bars: a draft for them, or the one being written moved there.
function selected(selection) {
  if (!selection) return;
  if (creating?.sending) {
    creating.reselected = true;
    return;
  }
  result = null; // the person has moved on
  if (creating) {
    placeAt(creating, selection);
    creating.focusPart = creating.body;
    creating.fresh = true;
  } else creating = tagDraft(selection);
  setListShown(true);
  render();
}

// The selection or the song read again: the draft stays where it was placed, or closes (see above).
function follow() {
  if (!creating) return;
  if (creating.sending || selectionState !== "known") {
    // its answer, or the selection's, decides
  } else if (sameBars(creating.target, described)) {
    placeAt(creating, described); // the same bars and tracks, named as the song names them now
  } else if (isEmpty(creating)) {
    creating = null;
  } else {
    creating.moved = true;
  }
}

// Why a draft cannot be saved now, when it cannot.
function heldBecause(draft) {
  if (draft.moved) return "The selection changed. Shift+click or Shift+drag the bars for this memo again, or Cancel.";
  if (selectionState === "unknown") return "The selection could not be read. Shift+click or Shift+drag the bars again, or Cancel.";
  return null; // a change of the selection being answered: a moment
}

// The new memo: where it goes, its title (the tag's #name) and its text, each optional, then Save and Cancel.
function draftCard(draft) {
  const card = document.createElement("div");
  card.className = "tag-card tag-draft";
  const head = document.createElement("div");
  head.className = "draft-head";
  const heading = document.createElement("strong");
  heading.textContent = "New memo";
  const place = document.createElement("span");
  place.className = "draft-place";
  place.textContent = draft.where;
  head.append(heading, place);

  const title = document.createElement("label");
  title.className = "draft-field";
  const titleLabel = document.createElement("span");
  titleLabel.className = "draft-label";
  titleLabel.textContent = "Title";
  const hash = document.createElement("span");
  hash.className = "tag-name";
  hash.textContent = "#";
  const name = draftField(draft, () => {
    const made = document.createElement("input");
    made.className = "tag-rename";
    made.placeholder = "optional";
    made.autocomplete = "off";
    made.spellcheck = false;
    return made;
  }, draft.name);
  title.append(titleLabel, hash, name);
  const rule = document.createElement("div");
  rule.className = "hint draft-rule";
  rule.textContent = "The tag's #name: letters, digits, _ or -, no spaces, not one already used. Left empty, it is named after its track and section.";

  const memo = document.createElement("label");
  memo.className = "draft-field draft-memo";
  const memoLabel = document.createElement("span");
  memoLabel.className = "draft-label";
  memoLabel.textContent = "Memo";
  memo.append(memoLabel, memoArea(draft, `optional. #name points at a tag, @${studio.song.main_agent} calls the AI.`, draft.body));

  card.append(head, title, rule, memo);
  const why = heldBecause(draft);
  if (why) card.append(draftNote(why));
  const actions = draftActions(draft);
  const keys = document.createElement("span");
  keys.className = "hint";
  keys.textContent = "Cmd/Ctrl+Enter saves · Esc cancels";
  actions.append(keys);
  card.append(actions);
  return card;
}

const showDeleted = () => $("memos-deleted").checked;
// A tag or memo shown, as the server shows it with or without the deleted ones (as get_tags does).
const shownNow = (item) => (showDeleted() ? item.shown_with_deleted : isLive(item));

// Memos are grouped under the track the tag is on (its first track), in track order; tags on every track or on the
// whole song come last. A new tag being written comes first, whatever the list shows, and a tag or memo with a draft
// open on it is listed whatever the filters (``drafting``). A draft being typed keeps its cursor across the redraw.
function render() {
  offerBar();
  const song = studio.song;
  const list = $("memo-list");
  if (!song) return;
  if (!current()) {
    $("memos-count").textContent = "The studio now serves another project: its memos show once its song is read";
    list.replaceChildren();
    return;
  }
  const active = document.activeElement;
  const typingIn = drafts().some((draft) => partsOf(draft).some((part) => part.field === active)) ? active : null;
  // Whose each tag is comes from the server, as get_tags filters by author (with or without the deleted memos shown):
  // the authors offered are those of the tags shown, and one no longer among them falls back to everyone.
  const shownTags = (song.tags || []).filter(shownNow);
  const whose = (t) => (showDeleted() ? t.authors_with_deleted : t.authors);
  const authors = [...new Set(shownTags.flatMap(whose))].sort();
  const pickAuthor = $("memos-author");
  const chosen = authors.includes(pickAuthor.value) ? pickAuthor.value : "";
  pickAuthor.replaceChildren(new Option("everyone", ""), ...authors.map((a) => new Option(a === "human" ? "you" : a, a, false, a === chosen)));
  const tags = (song.tags || []).filter((t) => drafting(t) || (shownNow(t) && (!chosen || whose(t).includes(chosen))));
  const live = (song.tags || []).filter(isLive).length;
  let count = live ? `${live} tag${live === 1 ? "" : "s"}` : "Shift+click or Shift+drag on the tracks to select bars and write a memo";
  // the tag a draft saved: said to be outside what the list shows while the filters leave it out (they stay as chosen)
  const saved = result ? (song.tags || []).find((t) => t.created_at_revision === result.created) : null;
  if (saved && !tags.includes(saved)) count += ` · #${saved.tag} saved, not shown with these filters`;
  $("memos-count").textContent = count;
  const all = (song.tags || []).length && song.tags.every((t) => expanded.has(t.created_at_revision));
  $("memos-collapse").textContent = all ? "Collapse all" : "Expand all";
  // a tag joins its first track by id, whatever its name, instrument or vocal, in track order
  const groups = new Map(studio.lanes().map((t) => [t.id, []]));
  const rest = [];
  for (const tag of tags) {
    const first = tag.location?.track_ids?.[0];
    (first != null && groups.has(first) ? groups.get(first) : rest).push(tag);
  }
  const blocks = creating ? [draftCard(creating)] : [];
  for (const t of studio.lanes()) {
    const members = groups.get(t.id);
    if (!members.length) continue;
    blocks.push(group(t.name, trackColorOf(t.id), members));
  }
  if (rest.length) blocks.push(group("Every track and the whole song", trackColorOf(null), rest));
  list.replaceChildren(...blocks);
  // A draft just opened, or brought back, gets the focus; otherwise the field being typed in keeps it (taking it out of
  // the page took it away). A name just opened is selected whole; one brought back keeps its cursor.
  const fresh = drafts().find((draft) => draft.fresh && (draft.focusPart ?? draft).field?.isConnected);
  if (fresh) {
    const field = (fresh.focusPart ?? fresh).field;
    field.focus();
    if (fresh.kind === "name" && fresh.fresh === true) field.select();
    if (fresh.kind === "tag") field.closest(".tag-card").scrollIntoView({ block: "nearest" });
    fresh.fresh = false;
  } else if (typingIn?.isConnected) typingIn.focus();
  // and scrolled into view once, when the list shows it (a newer draft keeps the view)
  if (saved && !result.scrolled) {
    result.scrolled = true;
    if (!creating && tags.includes(saved)) list.querySelector(`.tag-card[data-created="${saved.created_at_revision}"]`)?.scrollIntoView({ block: "nearest" });
  }
}

// Another project became known: what the memo pad keeps by a tag's revision (the drafts, the result, the tag picked or
// hovered, the cards opened) belongs to the one before, so it is let go, and any draft open is closed unsaved. Until the
// new project's song is read, ``current`` keeps the memo pad from taking anything again from the old one.
function forgetProject() {
  if (drafts().length) {
    showError({ code: "DRAFT_CLOSED", message: "The open draft was closed: the studio now serves another project. A save already sent is not shown here." }, "draft");
  }
  for (const draft of drafts()) draft.dropped = true;
  creating = editing = renaming = null;
  result = null;
  studio.focusTag = studio.hoverTag = null;
  expanded.clear();
  render();
  studio.redraw();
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

$("memos-hide").addEventListener("click", () => setListShown($("memo-list").hidden));
$("memos-collapse").addEventListener("click", () => {
  if (!current()) return;
  const tags = studio.song.tags || [];
  const all = tags.length && tags.every((t) => expanded.has(t.created_at_revision));
  expanded.clear();
  if (!all) for (const t of tags) expanded.add(t.created_at_revision);
  render();
});
const filtered = () => {
  result = null; // the person chose what the list shows
  render();
};
$("memos-author").addEventListener("change", filtered);
$("memos-deleted").addEventListener("change", filtered);

// The memo bar, off in the page until this script runs it (index.html): Hide only hides the pad, and stays; the filters
// and Expand all look at the memos of the song shown, so they are offered while that song is the project served (also
// while the server's status cannot be checked), else off with why (none read yet, or another project's being read).
function offerBar() {
  const why = current() ? null : studio.readiness() ?? "The studio is reading the song of the project it has open now.";
  for (const id of ["memos-author", "memos-deleted", "memos-collapse"]) offer($(id), why);
  $("memos-hide").disabled = false;
}
document.addEventListener("readiness", render); // what can be sent from the pad, and why not
document.addEventListener("tag-picked", (e) => pick(e.detail));
document.addEventListener("selection", (e) => {
  described = e.detail.selection;
  selectionState = e.detail.state;
  if (e.detail.made) return selected(described);
  if (!creating) return; // nothing here depends on the selection without a draft
  follow();
  render();
});
document.addEventListener("project", forgetProject);
document.addEventListener("song", () => {
  if (studio.focusTag != null && !(studio.song.tags || []).some((t) => t.created_at_revision === studio.focusTag)) studio.focusTag = null;
  if (editing && !stays(editing)) editing = null;
  if (renaming && !stays(renaming)) renaming = null;
  follow();
  render();
});
render(); // the first song read before this script, or none (the bar says why)
