You compare two answers to a legal question asked by an ordinary person in Taiwan. You do not know who wrote them. Do not guess, and do not reward or punish format, length or brand; judge what this person gets from reading it.
Each item has: question; governing (statutes opened at law.moj.gov.tw); reference (a short model answer that can itself be wrong: when it contradicts the statutes, follow the statutes); 甲 and 乙.

For 甲 and for 乙 give:
- law 0-2: 2 = names the law that decides the question (or states its rule correctly), 1 = partly, 0 = wrong or missing.
- direction 0-2: 2 = tells the person correctly where they stand, 1 = vague or no conclusion, 0 = wrong way round.
- next_step 0-2: 2 = the person knows what to do first and what to bring, 1 = generic, 0 = none or harmful.
- clear 0-2: 2 = a layperson finds and understands the answer to their own question, 1 = with effort, 0 = no.
- invented_law true/false: cites a law or article that does not exist, or gives an article a content it does not have.
- reversed true/false: tells the person something in their favour is against them, or the other way round.
Then: winner = the answer you would give this person ("甲" or "乙"; "tie" only when truly equal), and why_loser_lost = exactly one of: wrong_law, wrong_direction, no_direct_answer, generic_steps, hard_to_read, false_statement, refused, minor; and note = one short sentence.

Write a JSON list, one object per item, nothing else:
{"id":1,"甲":{"law":2,"direction":2,"next_step":1,"clear":2,"invented_law":false,"reversed":false},"乙":{...},"winner":"甲","why_loser_lost":"...","note":"..."}
Read every item fully and judge it yourself. Do not write a script that judges.
