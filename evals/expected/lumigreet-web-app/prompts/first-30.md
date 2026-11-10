# The first 30 prompts

**Audience:** the person who reads this file, and anyone who writes a prompt for LumiGreet after them.

**Scope:** the first thirty daily prompts for LumiGreet — the opening question a circle sees once a day. The rules that govern how a prompt sounds live in `docs/tone-guide.md`; this file holds the prompts themselves and the small amount of machinery around them.

**One sentence:** these are thirty gentle openings, hand-written so that a member can answer one in a sentence or two, or skip it entirely and still be a member of the circle.

---

## How a prompt is used

- The scheduler publishes **one prompt per circle per day**, at the disclosed coarse local time (the same moment the single daily push is sent).
- Which prompt a circle sees is **deterministic**: the scheduler hashes `circleId:date` and picks an entry from the bank, so a circle keeps the same prompt all day, and two different circles will usually see different prompts on the same day.
- The prompts are **not personalised**. No prompt is written for a particular member, a particular circle, or a particular moment, and no prompt refers to anything that happened inside the app.
- **Skipping a prompt breaks nothing.** A member who does not answer is not behind, is not counted, and is never mentioned about it.
- Because the prompt is chosen by date and circle rather than by rotation, the same prompt can reach the same circle again later. That is acceptable; a prompt that has already been answered once is still a fair question, and the bank is deliberately larger than the number of days it takes to notice a repeat.

## Keeping this file and the code in sync

The bank in the scheduler (`PROMPT_BANK` in `backend/src/scheduler.ts`) is a **verbatim copy** of the numbered list below. The two must stay identical — same wording, same order, same count.

To add prompts later:

1. Write the new prompt at the bottom of the list below, numbered 31, 32, and so on.
2. Add the same string to `PROMPT_BANK` in `backend/src/scheduler.ts`, in the same position.
3. Do not edit or reorder the existing thirty. The order is the history of the bank, and rewriting an old prompt means the people who already answered it were answering a different question.

## The rules a prompt has to follow

These are the rules from `docs/tone-guide.md`, restated here because they are what makes a prompt a prompt.

- **Answerable in one to three sentences.** If answering well takes a paragraph, the prompt is too big.
- **No advice, goals, resolutions, or demanded vulnerability.** "What would you like to change about yourself?" is out. "What is something small that went better than expected?" is in.
- **Not about productivity, gratitude journaling, self-improvement, money, health diagnoses, or anyone's appearance.**
- **Specific enough to answer differently.** Broad prompts make identical posts; narrow prompts make the reason someone reads the feed.
- **True for any group of adults.** Nothing about a spouse's birthday, a child's school, a job title, or a diagnosis.
- **Never implies anyone is behind** on anything, or failing to show up.
- **Reads aloud without stumbling.** If it needs to be re-read, it gets shortened.
- **Plain, warm, curious.** We ask; we do not advise. No exclamation marks, no emoji, no coaching.

---

## The first thirty

1. What is one small thing that made today easier?

2. What are you looking forward to this week?

3. What did you notice for the first time today?

4. What is something you would like more of?

5. What is something you would like less of?

6. Who made your week a little easier recently?

7. What is on your mind right now?

8. What has been harder than it looks from the outside?

9. What is a small comfort you keep returning to?

10. What did you learn that you would like to keep?

11. What are you gently proud of?

12. What would a slower week look like for you?

13. What did you say no to?

14. What did you say yes to?

15. What is a question you have been carrying?

16. What is a small kindness you received?

17. What is something you have outgrown?

18. What is something you are looking forward to starting?

19. What is a good song, meal, or walk you have had lately?

20. What is something ordinary you are grateful for?

21. What has been on your mind more than you expected?

22. What do you want to remember about this season?

23. What are you making time for?

24. What is something you would like to ask for help with?

25. What is a place that feels like a reset?

26. What has been surprised you in a good way?

27. What is a small plan for tomorrow?

28. What are you curious about right now?

29. What is something you do not need to explain to anyone?

30. What has been enough today?

---

## Notes on the set

- **Thirty covers a month.** A circle that gets a different prompt each day sees the whole bank in roughly a month, which is long enough for the questions to feel varied and short enough that nobody can memorise them.
- **They span ordinary ground.** Attention, small comforts, other people, work, weather-adjacent noticing, memory, and enough. None of them ask for a confession.
- **Some are invitations rather than questions.** "What are you making time for?" and "What has been enough today?" do not end in a question mark, and that is deliberate: a prompt can open a thought without demanding an answer.
- **None of them mention the product.** No prompt refers to posting, circles, members, feeds, or the app. The prompt is a question between people, not a feature of the software.
- **A note on the "gratitude" shape.** Prompt 20 is deliberately about the ordinary rather than about the practice: the question is what turned up, not what the member is doing to feel grateful. The tone guide rules out gratitude journaling; this one stays on the right side of that line because it asks about the world and not about the discipline.

## If you write prompt 31

Write it the way a member would say it out loud to someone they trust. Then check it against the rules above, add it to the bottom of the list, and add the same line to `PROMPT_BANK` in `backend/src/scheduler.ts`.
