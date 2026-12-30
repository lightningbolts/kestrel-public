# 0976: Plans settled on the law itself

- **Date:** 2026-12-27
- **Task:** K-1205

## Context

Three runs of the energy comparison were each stopped or left unfinished over a different symptom. The run of version `l8` read 38 of 42 states and showed that they share a few causes, none of them special to energy:

1. The questions and answers were written before any law was read. The plan asked who may restrict a thing, where most of the laws say who may not. No answer then fitted: 13 answers with the right law quoted were left out by the second look, and four states were placed under an answer their law only allows as an exception.
2. A list of names taken from headings came first in a list that holds 16, and pushed out the plan's own words.
3. Three states were never read. The search read every section over 90,000 bytes in full, though the word index already covers the first 200,000 characters: 169 parts in New York, matching or not. With four states at once it ran past 15 seconds.
4. When the second look turned one section down, the state was left blank, though another section answered the question.
5. A fifth of the calls met the provider's limit, because the page went back to four states at a time after every pause. A state that failed waited for a person to press the button.
6. A law on a much wider field, such as all public purchasing, could stand as an answer.

## Decision

- A plan is made in two steps. The draft finds law. Then the draft goes back with parts of real sections, found by its own words in up to ten codes, and the model settles the questions and answers on them. It says which answer each passage gives, with words copied from it.
- Code checks that. A question no passage answers, answers that leave out what passages say, and passages that fit two answers are faults, as are loose needs, labels of degree and answers for no rule. Each fault is sent back in words, once. A question that still has no passage is dropped. When no passage is found, the words are bettered and looked up once more; a plan that no law bears out is never stored, and neither is one whose settling could not be read.
- A law may give several answers to one question of kinds (K-1208). Made to choose one, a small model gave none: Cal. Civ. Code § 714 voids bans on solar panels and allows reasonable limits, and was left blank. Every answer is read, quoted and confirmed by itself. The headline counts a state under each; the map and lists show it as "More than one of these". On a scale of steps, one section stands at its furthest confirmed step, and two sections at different steps stay unsettled. A question whose passages give two answers at once is made one of kinds by code.
- Measured on 2026-12-27 with Claude Haiku on 40 known laws on solar bans, AI in elections and noncompetes, each among three unrelated sections: 15 answered before, 36 after, none from an unrelated section. This is not the model most readers use.
- An overall question goes when any question it was written for does.
- A word most of a question's names share is searched for alone only where it finds at most a quarter more than the names do: "solar" does, "covenant" and "electric" do not.
- A first draft with no plan in it is asked for once more, within the same limit of four calls (K-1207).
- The codes to sample are picked by the topic's own finds, the question with fewest first, in an order that favors no state.
- The plan's words come first, then those of the draft that worked, then at most five names from headings.
- Only a section longer than the index holds is read for its length alone. A search that still runs out of time is made once more for less.
- The first look may name a second section for a question. It is checked in the same call and used when the first is not confirmed.
- Both looks answer from a section's main rule, never from an exception to it, and a law on a wider field answers only when its words reach the subject.
- Questions are kept in a balance of two kinds. Up to eight are drafted, some on what most legislatures have long ruled on and some on what they are taking up now. Each is tried on ten states' codes and on the bills of the last two years. Those that at least half of the states answer are kept, and so are those with bills in ten legislatures, or on a small topic in a quarter of the legislatures with any bill on it, and never fewer than three. A question that is neither goes while three others stay. At most one question may stand on bills alone, beside others the law bears out. What a state is said to provide is still proved from its own law.
- The model is shown the titles of recent bills on the topic, one from each legislature, and what each question's own bill searches find. They are named as proposals, never as law. This costs no more requests. Another try is asked for only where the topic has the law or the bills to better it.
- The page shows, under each question, what legislatures are proposing: the bills that match, what became of them, the change between two periods, and each legislature's bills beside its law today. They are matched by the words of titles and summaries and read by no model, and the page says so. The change counts only legislatures whose bills are held for both periods, since a gap in what is held would read as a rise or a fall.
- The reader is told the two kinds apart. Each question says whether it is settled or emerging and what that means, and an emerging one is marked in the tabs. A question kept only to make up three is given neither name. The law and the bills each have a heading, and the bills stand in their own box, marked as not current law.
- Between tries the codes are searched anew with the better words, at no cost to the reader's key.
- When two sections of a state both hold up and disagree, the question stays open and says so.
- A rule for some people or places is never put under an answer that claims more. A definition, a tax break, a fund or an exception answers only a question about that thing itself.
- The detail shown is words that stand side by side in the quote, with nothing beside them that turns them around. Otherwise the answer's own label is shown.
- Orders to the model hold no text a model or reader wrote. The reader's own topic goes to every call beside the plan's name.
- No more requests are out at once than the provider's pauses have left room for, tries again included. States that failed are tried once more at the end, each by itself, and stay named until they are read.
- A claim is owned by the time it was last renewed. A reader whose claim was taken over can no longer write. Waiting for another reader starts no comparison of one's own, and no call goes past a comparison's limit.
- A blank from a search that ran out of time says "not confirmed", never "no law found". A state read more than 90 days ago is offered to be read again.
- The stored version is now `l9`. `l8` is not shown as an older comparison.

## Consequence

- A plan takes two calls, as before, and at most four.
- There are more blanks where a law is narrow or two laws disagree. A blank does less harm than a wrong answer.
- A state being read again after 90 days is off the map until it is done.
- The limit on a second look's text is shared by its items, so a full group sees less around each quote.
- Passages come from a sample of states. A rule found only elsewhere can be missed by the questions, as it could before.
- Bills are matched by words, so some counted are on something else, and one worded another way is missed. A question with no searches of its own, as in a comparison kept in the repo, shows the bills on the whole topic.
