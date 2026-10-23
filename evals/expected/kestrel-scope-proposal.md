# Kestrel Analytics: scope proposal for the new web page

Prepared for sign-off before any build work starts. One page, one reading of
the brief, one scope.

## Reading of the Brief

The brief we were given is one sentence: "We need a page that explains what we
do." It is not a specification, and it does not say who the page is for. Two
readings of it are defensible, and they produce different pages, different
copy and different amounts of work.

**Reading A** treats the reader as someone who already knows what a freight-cost
dashboard is. The page walks a buyer through the four modules -- Cost Explorer,
Lane Compare, Carrier Score and Alerts -- and ends with a sign-in call to
action. It carries no pricing and no contact form, because a reader who knows
the category does not need either yet.

**Reading B** treats the reader as someone who does not know the category. The
page explains the problem the dashboard solves in plain language, names the
same four modules so the reader can see the shape of the product, and ends
with a demo request form.

We took the reading for a reader who already knows the category, because the
request came from the head of sales and the product already has a list of
people who have asked to see the modules one by one. A page that explains the
category to a reader who knows it spends the reader's attention on something
they came to skip, and the sales team's follow-up calls are what this page is
for.

## Chosen Reading

Chosen: Reading A

The rest of this proposal describes the page we will build under Reading A.

## Page Sections

The page is one scrolling page with six level-2 sections, in this order:

1. **What this is** -- two sentences on what the dashboard does for an
   operations manager, and nothing else. No history, no company story.
2. **The four modules** -- Cost Explorer, Lane Compare, Carrier Score and
   Alerts, one subsection each, each saying what the module answers and what
   the reader sees on screen. These four are the spine of the page.
3. **How the data gets in** -- a short section on the carriers and shipment
   feeds the dashboard reads, because an operations manager's first question
   is whether it can read the feeds they already have.
4. **Who it is for** -- the roles the page speaks to, described in the reader's
   own terms. It is not a customer list and it carries no logos.
5. **What it does not do** -- the boundaries, so nobody builds a page that
   promises more than the product can answer on the first day.
6. **Sign in** -- the closing call to action, one button, pointing at the
   existing sign-in.

## Out of Scope

- **Pricing.** No tier, no price, no calculator. The sales team prices the
  deal, and a number on the page starts a negotiation the page cannot finish.
- **A demo request form.** The page is for people who already want the
  product. The form belongs on a separate campaign page, not on this one.
- **Customer logos and review counts.** We do not have permission to use the
  first and we will not publish the second.
- **A product tour, a video, and a live chat widget.** They add weight to the
  page and none of them is part of the four modules the page is about.
- **Any page that works on a narrow screen at the expense of the module
  sections.** The module sections are the page; the page stays usable on a
  phone, but the modules are not cut down to fit one.

## Acceptance

Three checks a reviewer can run on the finished page, and what a pass looks
like:

1. **The module check.** Open the page and count the modules. Cost Explorer,
   Lane Compare, Carrier Score and Alerts must each have its own subsection
   with a sentence saying what it answers. If a module is missing, or is
   folded into a paragraph, the page is not done.
2. **The claim check.** Read the page as a reader who does not know the
   category. Every claim on it must be something the four modules can show.
   No number, no customer, no result that the reader cannot verify from the
   product. If a sentence needs a statistic we do not have, it comes out.
3. **The action check.** The only call to action on the page is a sign-in
   button, it points at the existing sign-in, and the page contains no
   contact form, no pricing and no second button asking for anything else.

The proposal is a scope, not a copy deck: the copy is written against these
six sections, and any sentence that cannot pass the claim check does not ship.
