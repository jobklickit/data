# Backlog: find more relevant jobs

Goal: someone who knows what they like doing, but not the job titles, finds more
suitable openings. Items are in working order. Observations are from 22 December 2026.
The hands-on search checklist stays in [search-feedback.md](search-feedback.md).

## 1. Make related terms work in production

- [x] **Fill the suggestions once.** Done on 22 December with `make discover-skills-prod`
      (17 minutes). Python, SQL, Kubernetes, Data Scientist and DevOps Engineer now show
      suggestions; Kognitionswissenschaft, Parkinson and Klinische Forschung still don't.
- [ ] **Refresh them independently of the crawl.** `cli.py` calls `refresh()` only after
      `crawl()` returns, and no saved crawler log since 17 December reaches that step.
      Run it on a schedule. Near-duplicate merging is stuck too, and a finished crawl would
      not help: the crawler image runs `crawl --fetch-only`, which skips it, and
      `make embed-prod` only embeds. It needs `postprocess`, which refuses to start while a
      crawl runs.
- [x] **Accept umlauts in new phrases.** Fixed, but it isn't what niche terms were missing.
- [ ] **Learn terms the way ads write them.** "Erfahrung in der klinischen Forschung" yields only
      "Forschung", "Studium der Kognitionswissenschaft, …" and "Morbus Parkinson" yield nothing.
- [ ] **Check the vocabulary limit.** The runs of 22 and 23 December hit both caps in `learn`
      (1,536 skills, 512 titles), which keep the most frequent, so rare terms go first. Of 2,715
      titles with at least five jobs, 2,203 are cut, everything under 20 jobs: Medical Writer
      has 19, Clinical Research Associate 16. Count the skills too, then store pairs sparsely:
      memory now grows with the square of the total.
- [ ] **Suggest something for unknown terms.** `related()` needs an exact term, so
      "Kognitionswissenschaft" cannot match "Kognitionswissenschaften". When it finds nothing,
      offer the most frequent normalized titles among the top results, from several employers.

## 2. Measure relevance before tuning it

- [x] **Add specialist and career-change queries.** 15 added to `evaluation/queries.yaml`,
      from Kognitionswissenschaft and MEA Messungen to research to industry. Not judged yet.
- [ ] **Judge the top ten by hand.** No query has judgments yet, and the similar-job grades are
      AI estimates apart from one case. Start with the new queries.
      See the [evaluation guide](../evaluation/README.md#make-a-judged-comparison).
- [ ] **Stop lookalikes in niche searches.** Meaning-only matches need a similarity of 0.82,
      which is too low for rare words. "hela" returns HELLER-LEDER, HALO and Hello München at
      0.83, and "HeLa Zellen" 20 unrelated jobs without a single word match, while
      "Initiativbewerbung" scores about 0.9. "Elektrophysiologie" finds electricians at 0.85
      and "Parkinson" a parking service at 0.83, so 0.95 turns meaning off altogether. These
      are among the evaluation queries now. Judge them, then compare a higher
      `min_similarity` with a cut-off relative to the best match.
- [x] **Let "oder" find what each term finds.** Averaging the terms shrank a search: near
      Rottenburg, Neurodegeneration, Elektrophysiologie and Parkinson found 216, 233 and 34
      jobs alone and 22 together. Each now keeps its own matches (see
      [architecture](architecture.md)). More lookalikes come through too, until the item above.
- [x] **Exclude "Ph.D." and "Post-Doc" with "PhD" and "Postdoc".** Title filters missed 7 and
      52 titles, and "PhD" hid four jobs with Lymphdrainage.
- [x] **Put an employer's jobs first when it is searched by name.** The publisher cap had
      moved 12 of the 14 Hela jobs down.
- [x] **Keep foreign ads without a place out of the default search.** Skipped by the language of
      their text. English ads for jobs elsewhere ("US Experience") still get through.

## 3. Improve what the search compares

- [ ] **Decide on `EMBEDDING_INPUT=focused`.** Production embeds title, employer, place and the
      whole ad, cut at 512 tokens. With reranking, `focused` raised Precision@10 from 0.256 to
      0.276 on 1,000 sampled ads, using mostly AI grades. Confirm with hand-graded cases, then
      re-embed all jobs and switch worker and search together. Check the near-duplicate
      threshold first.
- [ ] **Recognize sections in more ads.** Tasks or requirements were found in 603 of those
      1,000 ads. The rest fall back to the full text, so `focused` cannot help them. Use
      `make discover-headings` and add each verified heading to `sections.yaml`.

## 4. Find more jobs at known employers

- [ ] **Check career sites that hit the depth limit.** Many generic boards stop with
      `discovery_depth_budget` (see `/web/stats`). Compare about 20 with the employer's own
      page. Raise `generic_max_depth` only if jobs are missing and the crawl can afford it.
- [x] **Read large boards in full.** The generic adapter read the same first 500 job pages of
      a sitemap every crawl, or 50 pages when the sitemap also listed menu pages. See
      [sources.md](sources.md#generic-and-successfactors-freshness).
- [ ] **Add Workday tenants with DACH jobs.** CC-MAIN-2026-47 names 1,896 tenants; 211 have an
      indexed job URL with a DACH country in it, 170 of them not listed. Their sitemaps list the
      jobs of all countries and Workday answers 429 after about 100 pages, so read only the URLs
      that name a DACH place.
- [x] **Career pages that link to jobs without markup.** Read as text since 23 December 2026, see
      [sources.md](sources.md#job-pages-only-a-career-page-links-to). Check after the first full
      crawl how many such jobs came in and how many of them closed again.
- [ ] **Decide when an unseen job closes.** Nothing closes by age. On 18 December, 9,015 of
      419,495 open jobs had not been seen for four weeks, 4,491 for six. Closing them needs a
      crawl that reaches every board first, or live jobs disappear.
- [ ] **Get a crawl to finish.** The saved logs all stop partway. Find out why, and whether the
      boards at the end of the order go stale.

## 5. Help when a search finds too little

- [ ] **Show what loosening a filter adds.** An empty result only says "weniger Filter". Offer
      up to three single changes with their extra job count, such as a larger radius or hybrid
      work. Count from the in-memory index and never change a filter without a click.
- [ ] **Speed up new searches.** Uncached searches took 5 to 19 seconds, a repeated one 0.1.
      Measure encoding, database and index time with and without a running crawl before
      changing anything. Parallel searches can also get a 503 that the website does not retry.

## Later

- [ ] Agent access: Cloudflare rejects Python's default client with error 1010, also on
      `/llms.txt`, while curl gets through. This may explain the block noted in
      [search-feedback.md](search-feedback.md).

## Not planned

- Clustering all ads (HDBSCAN) or a larger embedding model, until judged queries show a need.
- A hand-kept list of occupations. Related terms come from the ads themselves.
- An employer heatmap or employer profiles.
