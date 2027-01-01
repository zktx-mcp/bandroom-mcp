// A discussion is one tag identified by creation revision. Its first memo and replies share a location.
import { change, isLive, offer, showError, studio } from "./app.js";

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
// What the person is writing: a memo (editing), a tag edit (changingTag) or a new tag (creating). A draft is kept
// here, not in the page, and owns its fields, each made once: a redraw puts that same field back with its text and
// cursor, and keeps the focus on it. A draft stays until the server accepts it, so a refused one can be corrected and
// sent again. Each has kind ("memo", "name", "move" or "tag"), its text (``text``, or ``name`` and ``body`` for a new tag, each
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
let changingTag = null; // a saved tag’s name or location
let creating = null; // a new discussion with its own editable range
// The tag made at revision `created`, as the song shown has it: deleted ones too (the song gives every tag).
const tagMade = (created) => studio.song?.tags?.find((t) => t.created_at_revision === created) ?? null;
const draftOn = (draft, tag) => draft?.created === tag.created_at_revision;
const drafts = () => [creating, editing, changingTag].filter(Boolean);
// A tag name as typed: white space at either end does not count (as the server finds names).
const typedName = (text) => text.trim();

// Whether a draft holds what the person wrote, or was sent: another opened in its place would lose it.
function holds(draft) {
  if (!draft) return false;
  if (draft.sending || draft.text !== draft.start) return true;
  if (draft.kind === "tag" && (draft.name.text || draft.body.text)) return true;
  return !!draft.fields && (draft.whole.checked !== draft.whole.defaultChecked
    || [draft.from, draft.to].some((el) => el.value !== el.defaultValue || el.validity.badInput));
}
const tagChange = (draft) => draft.kind === "name" || draft.kind === "move";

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
  const open = tagChange(draft) ? changingTag : editing;
  if (holds(open)) {
    open.fresh = "kept"; // focused again, where its cursor was
    return render();
  }
  draft.fresh = true;
  draft.start = draft.text;
  if (tagChange(draft)) changingTag = draft;
  else editing = draft;
  render();
}

// A tag or memo listed: as the filters show it, or because a draft is open on it.
const drafting = (tag) => draftOn(editing, tag) || draftOn(changingTag, tag);

function closeDraft(draft) {
  if (draft.sending) return; // a new tag already sent cannot be called back: its answer decides
  if (editing === draft) editing = null;
  if (changingTag === draft) changingTag = null;
  if (creating === draft) creating = null;
  render();
}

async function submit(draft) {
  if (draft.sending || deletedWhy(draft) || !validRange(draft)) return; // kept as typed; the note under it says why
  const request = draft.request(draft);
  if (!request) return closeDraft(draft);
  if (studio.readiness()) return; // kept as typed; its Save says why it cannot be sent now (Cmd/Ctrl+Enter as Save)
  draft.sending = true;
  render();
  const refused = await act(request.path, request.body, (made) => {
    if (editing === draft) editing = null;
    if (changingTag === draft) changingTag = null;
    if (!draft.dropped) draft.saved?.(made);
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
    const link = document.createElement(m.deleted ? "span" : "button");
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

// A card's data-created is its tag's revision, as a string.
function hover(created) {
  if (studio.hoverTag === created) return;
  studio.hoverTag = created;
  for (const card of document.querySelectorAll(".tag-card")) card.classList.toggle("lit", [created, studio.focusTag].includes(Number(card.dataset.created)));
  studio.redraw();
}

// Both opening a card and following a mention reveal the discussion without seeking.
function openDiscussion(created) {
  expanded.add(created);
  studio.focusTag = created;
  const tag = tagMade(created);
  if (tag) studio.revealBar(covers(tag, activeBar) ? activeBar : tag.location?.ranges[0]?.[0]);
}

function pick(created) {
  activeBar = null;
  $("memos-author").value = "";
  openDiscussion(created);
  render();
  document.querySelector(`.tag-card[data-created="${created}"]`)?.scrollIntoView({ block: "nearest" });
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
  area.setAttribute("aria-label", draft.kind === "tag" ? "Memo" : draft.reply ? "Write under this tag" : "Edit memo");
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
  if (draft.sending) save.disabled = true;
  const cancel = button("Cancel", draft.cancelTitle ?? "Cancel (Esc)", () => closeDraft(draft));
  cancel.disabled = !!draft.sending;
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
  const reply = memo !== tag.memos[0]; // timeline includes the deleted first memo too
  row.className = "memo" + (reply ? " reply" : "") + (memo.deleted ? " gone" : "");
  const head = document.createElement("div");
  head.className = "memo-head";
  head.textContent = `${reply ? "Reply · " : ""}${memo.author === "human" ? "you" : memo.author}${memo.status ? " · " + memo.status : ""}`;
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
    row.append(memoText(memo.text, memo.mentions));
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

function tagName() {
  const field = draftField(changingTag, () => {
    const input = document.createElement("input");
    input.className = "tag-rename";
    input.setAttribute("aria-label", "Rename tag");
    return input;
  });
  field.title = studio.readiness() ?? deletedWhy(changingTag) ?? "Enter to rename, Esc to keep the name";
  return field;
}

function tagCard(tag) {
  const created = tag.created_at_revision;
  const card = document.createElement("div");
  card.className = "tag-card" + (tag.deleted ? " gone" : "") + (studio.focusTag === created ? " lit" : "");
  card.dataset.created = created;
  const at = tag.location;
  const where = !at ? "Whole song" : at.ranges.length ? `Bars ${at.bars}` : "Location lost";
  const shown = tag.memos.filter((memo) => shownNow(memo) || isEditing(tag, memo));
  const root = tag.memos[0];
  const replies = shown.filter((memo) => memo !== root).length;
  const open = expanded.has(created) || drafting(tag);
  const heading = button("", `${where} · #${tag.tag}`, () => {
    if (expanded.has(created) && studio.focusTag === created && !drafting(tag)) {
      expanded.delete(created);
      studio.focusTag = null;
    } else {
      openDiscussion(created);
    }
    render();
  });
  heading.className = "tag-head";
  heading.setAttribute("aria-expanded", String(open));
  const meta = document.createElement("span");
  meta.textContent = `${open ? "▾" : "▸"} ${where} · ${replies} ${replies === 1 ? "reply" : "replies"}${tag.deleted ? " · deleted" : ""}`;
  const title = document.createElement("strong");
  title.className = "fits";
  title.textContent = `#${tag.tag} · ${tag.author === "human" ? "you" : tag.author}`;
  heading.append(meta, title);
  if (!open && root && shownNow(root)) {
    const preview = document.createElement("span");
    preview.className = "fits";
    preview.textContent = root.text;
    heading.append(preview);
  }
  card.append(heading);
  if (at?.missing) {
    const original = at.sections.map((s) => `${s.section} ${s.from_bar}–${s.to_bar}`).join(", ");
    card.append(draftNote(`Marked in ${original}. ${at.missing.join(" ")}`));
  }
  if (open) {
    const actions = document.createElement("div");
    actions.className = "draft-actions";
    if (tag.deleted) {
      actions.append(sends(button("Restore", "Restore this tag", () => act("/api/tags/restore", { tag: created }))));
    } else {
      actions.append(
        button("Rename", "Rename this tag", () => openDraft(renameDraft(created, tag.tag))),
        button("Move", "Change the bars or choose the whole song", () => openDraft(moveDraft(tag))),
        sends(button("Delete tag", "Delete this tag with its memos", () => act("/api/tags/delete", { tag: created }))),
      );
    }
    card.append(actions);
    if (draftOn(changingTag, tag)) {
      if (changingTag.kind === "move") card.append(rangeFields(changingTag));
      else card.append(tagName());
      const why = deletedWhy(changingTag);
      if (why) card.append(draftNote(why));
      card.append(draftActions(changingTag));
    }
    if (root?.deleted && !showDeleted()) card.append(draftNote("First memo deleted"));
    for (const memo of shown) card.append(memoView(tag, memo));
    if (isEditing(tag, null)) {
      card.append(editor(editing, `#name points at a tag. @${studio.song.main_agent} calls the AI.`));
    } else if (!tag.deleted) {
      card.append(button(root ? "Reply" : "Write a memo", "Write under this tag", () => openDraft(memoDraft(created, null))));
    }
  }
  card.addEventListener("mouseenter", () => hover(created));
  card.addEventListener("mouseleave", () => hover(null));
  return card;
}

// Keep a range with the draft, independent of later score selections, list filters or playhead motion.
// Only an intact single span can prefill a move without silently changing the scope.
function rangeFields(draft) {
  if (!draft.fields) {
    const fields = document.createElement("div");
    fields.className = "range-fields";
    for (const [key, label] of [["whole", "Whole song"], ["from", "From"], ["to", "To"]]) {
      const input = document.createElement("input");
      input.type = key === "whole" ? "checkbox" : "number";
      const field = document.createElement("label");
      field.append(label, input);
      fields.append(field);
      if (key === "whole") {
        input.defaultChecked = draft.whole;
        input.onchange = () => rangeFields(draft);
      } else {
        input.required = true;
        input.min = 1;
        input.defaultValue = draft[key] ?? "";
      }
      draft[key] = input;
    }
    fields.addEventListener("keydown", (event) => {
      if (event.isComposing) return;
      if (event.key === "Escape") closeDraft(draft);
      if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) submit(draft);
    });
    draft.fields = fields;
    if (draft.kind === "move") draft.field = draft.whole.checked ? draft.whole : draft.from;
  }
  draft.whole.disabled = !!draft.sending;
  for (const field of [draft.from, draft.to]) {
    field.disabled = !!draft.sending || draft.whole.checked;
    field.max = studio.song.bars.length;
  }
  return draft.fields;
}

function validRange(draft) {
  if (!draft.fields || draft.whole.checked) return true;
  draft.to.min = draft.from.value || 1;
  return draft.from.reportValidity() && draft.to.reportValidity();
}

function locationOf(draft) {
  if (draft.whole.checked) return draft.kind === "move" ? { whole_song: true } : {};
  return { from_bar: draft.from.valueAsNumber, to_bar: draft.to.valueAsNumber };
}

function moveDraft(tag) {
  const at = tag.location;
  const [from, to] = at && !at.missing && at.ranges.length === 1 ? at.ranges[0] : [];
  return {
    kind: "move", created: tag.created_at_revision, from, to, whole: !at,
    request: (draft) => ({ path: "/api/tags/set", body: { tag: draft.created, ...locationOf(draft) } }),
    saved: () => { activeBar = null; },
  };
}

let activeBar = null;
let result = null;
function tagDraft() {
  const selected = studio.markedBars();
  const here = selected?.from_bar ?? activeBar;
  const draft = {
    kind: "tag", name: { text: "" }, body: { text: "" }, fresh: true, label: "Tag",
    from: here, to: selected?.to_bar ?? activeBar, whole: !here,
    saveTitle: "Save the tag (Cmd/Ctrl+Enter)", cancelTitle: "Discard this draft and keep the selection (Esc)",
    request: () => {
      const name = typedName(draft.name.text);
      const text = draft.body.text;
      if (!name && !text.trim()) return null;
      return { path: "/api/tags/create", body: { ...locationOf(draft), ...(name ? { tag: name } : {}), ...(text.trim() ? { text } : {}) } };
    },
    saved: (made) => {
      if (draft.dropped) return;
      expanded.add(made.created_at_revision);
      studio.focusTag = made.created_at_revision;
      result = { created: made.created_at_revision, scrolled: false };
      if (creating === draft) creating = null;
    },
    failed: (reason) => {
      if (draft.dropped || creating !== draft) return;
      draft.focusPart = reason.where === "tag" ? draft.name : draft.body;
      draft.fresh = true;
    },
  };
  draft.focusPart = draft.body;
  return draft;
}

function draftCard(draft) {
  const card = document.createElement("div");
  card.className = "tag-card tag-draft";
  const title = document.createElement("label");
  title.className = "draft-field";
  const name = draftField(draft, () => {
    const input = document.createElement("input");
    input.placeholder = "Optional · letters, digits, _ or -";
    input.autocomplete = "off";
    input.spellcheck = false;
    return input;
  }, draft.name);
  title.append("Title #", name);
  const memo = memoArea(draft, `Memo · #name links a tag, @${studio.song.main_agent} calls the AI`, draft.body);
  const rule = document.createElement("small");
  rule.textContent = "Unique title without spaces, or leave blank for an automatic name.";
  card.append(rangeFields(draft), title, rule, memo, draftActions(draft));
  return card;
}

const showDeleted = () => $("memos-deleted").checked;
// A tag or memo shown, as the server shows it with or without the deleted ones (as get_tags does).
const shownNow = (item) => (showDeleted() ? item.shown_with_deleted : isLive(item));

// Filter whole discussions by the server's ranges. An open draft stays accessible without entering the count.
const covers = (tag, bar) => tag.location?.ranges.some(([a, b]) => a <= bar && bar <= b);

function render() {
  offerBar();
  const song = studio.song;
  const list = $("memo-list");
  if (!song) return;
  if (!current()) {
    $("memos-count").textContent = "Waiting for the current work";
    $("memos-hide").textContent = "Memos";
    list.replaceChildren();
    return;
  }
  const active = document.activeElement;
  const focusedCard = active?.closest(".tag-card")?.dataset.created;
  const wasHeading = active?.classList.contains("tag-head");
  // Whose each tag is comes from the server, as get_tags filters by author (with or without the deleted memos shown):
  // the authors offered are those of the tags shown, and one no longer among them falls back to everyone.
  const shownTags = song.tags.filter(shownNow);
  $("memos-hide").textContent = `Memos · ${song.tags.filter(isLive).length}`;
  const whose = (t) => (showDeleted() ? t.authors_with_deleted : t.authors);
  const authors = [...new Set(shownTags.flatMap(whose))].sort();
  const pickAuthor = $("memos-author");
  const chosen = authors.includes(pickAuthor.value) ? pickAuthor.value : "";
  pickAuthor.replaceChildren(new Option("everyone", ""), ...authors.map((a) => new Option(a === "human" ? "you" : a, a, false, a === chosen)));
  const tags = shownTags.filter((t) => (!chosen || whose(t).includes(chosen)) && (!activeBar || covers(t, activeBar)));
  const outside = song.tags.filter((tag) => drafting(tag) && !tags.includes(tag));
  const saved = result && tagMade(result.created);
  const count = `${activeBar ? `Bar ${activeBar} · ` : ""}${tags.length} ${tags.length === 1 ? "discussion" : "discussions"}`;
  $("memos-count").textContent = count;
  $("all-bars").hidden = !activeBar;
  const all = tags.length && tags.every((t) => expanded.has(t.created_at_revision));
  $("memos-collapse").textContent = all ? "Collapse all" : "Expand all";
  $("memos-collapse").disabled = !tags.length;
  $("memos-collapse").onclick = () => {
    for (const t of tags) {
      if (all) expanded.delete(t.created_at_revision);
      else expanded.add(t.created_at_revision);
    }
    if (all) studio.focusTag = null;
    render();
  };
  const blocks = creating ? [draftCard(creating)] : [];
  if (saved && !tags.includes(saved)) blocks.push(draftNote(`#${saved.tag} saved outside these filters.`));
  blocks.push(...tags.map(tagCard));
  if (outside.length) blocks.push(draftNote("Open drafts outside these filters"), ...outside.map(tagCard));
  if (!blocks.length) blocks.push(draftNote("No discussions here. Choose Memo to start one."));
  list.replaceChildren(...blocks);
  studio.hoverTag = null;
  studio.redraw();
  // A draft just opened, or brought back, gets the focus; otherwise the field being typed in keeps it (taking it out of
  // the page took it away). A name just opened is selected whole; one brought back keeps its cursor.
  const fresh = drafts().find((draft) => draft.fresh && (draft.focusPart ?? draft).field?.isConnected);
  if (fresh) {
    const field = (fresh.focusPart ?? fresh).field;
    field.focus();
    if (fresh.kind === "name" && fresh.fresh === true) field.select();
    if (fresh.kind === "tag") field.closest(".tag-card").scrollIntoView({ block: "nearest" });
    fresh.fresh = false;
  } else if (active?.isConnected && list.contains(active)) active.focus({ preventScroll: true });
  else if (wasHeading && focusedCard) list.querySelector(`[data-created="${focusedCard}"] .tag-head`)?.focus({ preventScroll: true });
  // and scrolled into view once, when the list shows it (a newer draft keeps the view)
  if (saved && !result.scrolled && list.clientHeight) {
    result.scrolled = true;
    if (!creating && tags.includes(saved)) list.querySelector(`.tag-card[data-created="${saved.created_at_revision}"]`)?.scrollIntoView({ block: "nearest" });
  }
}

// Another project became known: what the memo pad keeps by a tag's revision (the drafts, the result, the tag picked or
// hovered, the cards opened) belongs to the one before, so it is let go, and any draft open is closed unsaved. Until the
// new project's song is read, ``current`` keeps the memo pad from taking anything again from the old one.
function forgetProject() {
  if (drafts().length) {
    showError({ code: "DRAFT_CLOSED", message: "The open draft was closed: the studio now serves a different work or project. A save already sent is not shown here." }, "draft");
  }
  for (const draft of drafts()) draft.dropped = true;
  creating = editing = changingTag = null;
  result = null;
  activeBar = studio.focusTag = studio.hoverTag = null;
  $("memos-author").value = "";
  $("memos-deleted").checked = false;
  expanded.clear();
  render();
  studio.redraw();
}

$("new-memo").addEventListener("click", () => {
  if (!current()) return;
  if (!holds(creating)) creating = tagDraft();
  creating.fresh = true;
  studio.showMemos();
  render();
});

function atBar(bar) {
  if (!current()) return;
  activeBar = bar;
  studio.revealBar(bar);
  studio.focusTag = studio.hoverTag = result = null;
  $("memos-author").value = "";
  $("memos-deleted").checked = false;
  studio.showMemos();
  render();
  $("memo-list").scrollTop = 0;
}
document.addEventListener("memo-bar", (e) => atBar(e.detail));
$("all-bars").onclick = () => atBar(null);
const filtered = () => {
  result = null; // the person chose what the list shows
  render();
};
$("memos-author").addEventListener("change", filtered);
$("memos-deleted").addEventListener("change", filtered);

// Browsing and draft entry are local. Only submitting an edit needs a connected server.
function offerBar() {
  const why = current() ? null : studio.readiness() ?? "The studio is reading the song of the project it has open now.";
  for (const id of ["new-memo", "memos-author", "memos-deleted", "memos-collapse", "all-bars"]) offer($(id), why);
}
document.addEventListener("readiness", render); // what can be sent from the pad, and why not
document.addEventListener("project", forgetProject);
document.addEventListener("song", () => {
  if (studio.focusTag != null && !tagMade(studio.focusTag)?.shown) studio.focusTag = null;
  studio.hoverTag = null;
  if (editing && !stays(editing)) editing = null;
  if (changingTag && !stays(changingTag)) changingTag = null;
  if (activeBar > studio.song.bars.length) activeBar = null;
  render();
});
render(); // the first song read before this script, or none (the bar says why)
