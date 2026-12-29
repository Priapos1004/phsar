# Curation rubric

What decides a merge, split or delete candidate. A reviewer reads this whole. The examples
are the user's own decisions; a new case follows the closest one.

Doubt goes towards keeping: a dismissal can be taken back, a delete
[destroys](../../../docs/features/curation.md#what-deletion-costs), and a block is permanent.

**An earlier dismissal is no reason by itself**, in any queue: the decision can have been wrong,
or a merge can have changed the case (Dino Mecard is a chain of its own only once its film is in
the row). Judge what is best for the data now, and where that differs, ask the user to
[take the dismissal back](../../../docs/features/curation.md#the-shared-lifecycle).

## First: is it a merge to split?

Two series that belong apart can still need the merge
([why](../../../docs/features/relations.md#executing-a-merge-or-split)).

- **The sign:** one side lists, as a `side_story`, an entry of the very series the other side
  is: Vigilante in My Hero Academia, Titipo in Tayo, Wu Geng Ji in Qin's Moon, Battle Planet in
  Bakugan.
- **Then merge, always**, even when the series are clearly separate.
- **Whether it leaves again is the split section's call.**
- **Check that the split will come up:** `queue.md` lists it under the merge, as "Split after the
  merge". A listed split doesn't make a merge one to split: a separate series (a Gundam timeline)
  raises one too. Where it lists none, the merge leaves the spin-off inside the parent, so ask the
  user first.
  If that is for want of a season MAL has and the catalogue lacks, ask them to scrape it and
  merge it into the spin-off before the parent (Revelation in Qin's Moon).
- **Flag a stranded season without a candidate too.** A row in `queue.md` can hold one season
  of another series whose rest isn't in the catalogue. Scraping that series raises the merge.

## Merge: is it the same story?

- **Merge a continuation:** a sequel, prequel, recap or short extra of a story already in
  the row, even where the detector only matched titles (Azur Lane's anniversary shorts).
- **Merge what MAL calls an `alternative_version`** of an entry in the row, when each half
  holds seasons of the other's story (Tsukiuta ← Tsukipro).
- **Dismiss a separate cast or continuity under a shared brand**, which MAL usually calls an
  `alternative_setting`: Precure generations, BanG Dream! / MyGO!!!!! / Argonavis, the
  iDOLM@STER branches, Gundam timelines, Aikatsu! / Aikatsu Stars!.
- **Dismiss a full remake with a following of its own** where the merge would relabel it a side
  story (Gegege no Kitarou 1968 / 2018).

For a pair raised by anything but `relation_link`, open the MAL links in `queue.md` and read which
relation MAL gives the two. None at all may be a new season MAL hasn't linked yet (Eagle Talon ←
Taka no Tsume XX), so it is no reason to dismiss.

## Split: would it stand as its own series?

- **Split a chain with its own leads and story**, or a reboot: Railgun out of Index, Vigilante out
  of My Hero Academia, Titipo out of Tayo, Battle Planet out of Bakugan, Mecard Ball out of
  Turning Mecard.
- **Dismiss when the leads and the story carry on**, whatever MAL calls it. Dragon Ball Super is
  a `side_story` of Z on MAL and stays with it.
- **Dismiss when the row's own title is the odd one out:** a special that became the anchor
  makes the real seasons look like the outsiders (What's Wrong with My Big Brother).
- **Dismiss a small spin-off with the parent's cast:** Bungou Stray Dogs Wan!.
- **Judge the split as a whole**, since it
  [moves every chain it lists](../../../docs/features/relations.md#executing-a-merge-or-split) at
  once.
  - **Dismiss it when it would tear one story apart**, whatever else it moves: Pleasant Goat's
    films and later seasons, listed beside its Fun Class.
  - **Read what would stay.** Films or specials left behind that belong to a leaving chain
    speak against a split, unless they are minor.

**Dismiss a merge candidate between the halves of a split**, whatever raised it, as between My
Hero Academia and Vigilante: neither holds a season of the other any more.

## Delete: does it matter outside MAL?

A low vote count is why the entry is in the queue, so it is no evidence. Look it up under its
**native title**; same-named works from other years are common.

**Keep** when one of these holds:

- **It belongs to a franchise**, including one MAL doesn't link: Pororo, Doraemon, GG Bond.
- **A series had a real run:** a national broadcaster, a big platform's own production, a later
  season, or a dozen or more full-length episodes.
- **A film found an audience or recognition:** a box office of about 10M CNY or the local
  equivalent, thousands of ratings on a local site such as Douban, a national film award's
  nomination, or a known work behind it.
- **A short won a major award** (Annecy, Golden Horse, Krakow, Sitges) or a well-known regional
  or student one (Taipei Film Awards, FIRST in Xining, Student Academy Awards), or was nominated
  for a Golden Rooster. Any other selection or nomination is not enough, the Golden Horse's
  included.
- **It is widely known where it comes from:** tens of millions of plays, or a published source
  with readers of its own.

**Delete** the rest: minor releases, web series of one- to three-minute episodes without an
audience, films with no trace beyond a database page.

**[Block](../../../docs/features/curation.md#blacklisting-is-a-separate-choice)** on top only when
it is no real film or series and nobody would look for it: self-released and student shorts,
pilot films, promos, awareness clips, mascot and planetarium shorts.

**A `sweep_404` row** left MAL itself, so the list above doesn't apply, even inside a franchise.
Delete it after checking whether MAL replaced it with another entry; whether to block it is
[a separate choice](../../../docs/features/curation.md#blacklisting-is-a-separate-choice).

**Leave to the user** anything rated or watchlisted, and any call that rests on one weak source.

### Where the evidence is

| From | Look at |
|---|---|
| China, Taiwan | Maoyan, The Numbers, Douban, Bilibili play counts, the Golden Horse, Golden Rooster, Taipei Film Awards and FIRST lists |
| Korea | Cine21 and KOBIS admissions, Korean Wikipedia and Namuwiki for the broadcaster and seasons |
| Japan | eiga.com, Natalie, the official site, Japanese Wikipedia |
| Shorts | the festival's own site; the YouTube page for its view count |

Cite the figure with its source, and write "nothing found" where there is none: a blocked page
is not a zero.

### Sources not to query

| Source | Why |
|---|---|
| Jikan | It mirrors MAL, so it has nothing that the catalogue or the entry's MAL page lacks |
