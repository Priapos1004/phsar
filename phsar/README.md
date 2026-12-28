# phsar Webapp

<details>
<summary>Click to see folder structure</summary>

<!-- To regenerate: git ls-files phsar/ | grep -v 'package-lock' | tree --fromfile -n --charset utf-8 -->
<!-- Then collapse ui/ subdirectories to keep it readable -->

```text
phsar/
├── .dockerignore
├── .env                  # local credentials (not tracked)
├── .env.example
├── Dockerfile
├── docker/
│   └── entrypoint.sh     # applies alembic migrations before starting uvicorn
├── db/
│   └── Dockerfile        # the production database: PostgreSQL + pgvector
├── app/
│   ├── core/
│   │   ├── config.py
│   │   ├── db.py
│   │   ├── db_extensions.py
│   │   ├── dependencies.py
│   │   ├── job_versions.py
│   │   ├── logging_config.py
│   │   ├── maintenance.py
│   │   ├── maintenance_middleware.py
│   │   └── security.py
│   ├── daos/
│   │   ├── anime_completion_dao.py
│   │   ├── anime_dao.py
│   │   ├── base_dao.py
│   │   ├── base_mal_id_dao.py
│   │   ├── browse_dao.py
│   │   ├── delete_candidate_dao.py
│   │   ├── discover_progress_dao.py
│   │   ├── galaxy_dao.py
│   │   ├── genre_dao.py
│   │   ├── job_dao.py
│   │   ├── media_dao.py
│   │   ├── media_projections.py
│   │   ├── media_unwanted_dao.py
│   │   ├── merge_candidate_dao.py
│   │   ├── rating_dao.py
│   │   ├── recommendation_dao.py
│   │   ├── registration_token_dao.py
│   │   ├── search_filters.py
│   │   ├── split_candidate_dao.py
│   │   ├── studio_dao.py
│   │   ├── tag_dao.py
│   │   ├── user_dao.py
│   │   ├── user_settings_dao.py
│   │   ├── watch_event_dao.py
│   │   └── watchlist_dao.py
│   ├── exceptions.py
│   ├── main.py
│   ├── models/
│   │   ├── anime.py
│   │   ├── anime_completion.py
│   │   ├── anime_freshness.py
│   │   ├── anime_search.py
│   │   ├── base.py
│   │   ├── browse.py
│   │   ├── delete_candidate.py
│   │   ├── discover_progress.py
│   │   ├── galaxy.py
│   │   ├── genre.py
│   │   ├── job.py
│   │   ├── media.py
│   │   ├── media_freshness.py
│   │   ├── media_genre.py
│   │   ├── media_relation_edges.py
│   │   ├── media_search.py
│   │   ├── media_studio.py
│   │   ├── media_unwanted.py
│   │   ├── merge_candidate.py
│   │   ├── rating_search.py
│   │   ├── ratings.py
│   │   ├── recommendation.py
│   │   ├── registration_token.py
│   │   ├── split_candidate.py
│   │   ├── studio.py
│   │   ├── tag.py
│   │   ├── user_settings.py
│   │   ├── user_settings_event.py
│   │   ├── user_visible_media.py
│   │   ├── users.py
│   │   ├── watch_event.py
│   │   ├── watchlist.py
│   │   └── watchlist_event.py
│   ├── routers/
│   │   ├── admin.py
│   │   ├── admin_completion.py
│   │   ├── admin_delete.py
│   │   ├── admin_galaxy.py
│   │   ├── admin_jobs.py
│   │   ├── admin_merge.py
│   │   ├── admin_split.py
│   │   ├── auth.py
│   │   ├── browse.py
│   │   ├── filters.py
│   │   ├── jobs.py
│   │   ├── library.py
│   │   ├── maintenance.py
│   │   ├── media.py
│   │   ├── ratings.py
│   │   ├── search.py
│   │   ├── users.py
│   │   └── watchlist.py
│   ├── schemas/
│   │   ├── admin_schema.py
│   │   ├── anime_schema.py
│   │   ├── auth_schema.py
│   │   ├── backup_schema.py
│   │   ├── browse_schema.py
│   │   ├── common_schema.py
│   │   ├── galaxy_schema.py
│   │   ├── genre_schema.py
│   │   ├── job_schema.py
│   │   ├── maintenance_schema.py
│   │   ├── media_filter_schema.py
│   │   ├── media_schema.py
│   │   ├── rating_schema.py
│   │   ├── recommendation_schema.py
│   │   ├── search_schema.py
│   │   ├── tag_schema.py
│   │   ├── user_settings_schema.py
│   │   └── watchlist_schema.py
│   ├── seeders/
│   │   ├── anime_title_backfiller.py
│   │   ├── browse_seeder.py
│   │   ├── embedding_backfiller.py
│   │   ├── genre_seeder.py
│   │   ├── relation_backfiller.py
│   │   ├── split_candidate_backfiller.py
│   │   └── user_seeder.py
│   └── services/
│       ├── _pg_subprocess.py
│       ├── admin_service.py
│       ├── admin_stats_service.py
│       ├── anime_relation_service.py
│       ├── anime_search_service.py
│       ├── anime_service.py
│       ├── anime_summary.py
│       ├── auth_service.py
│       ├── backup_dispatcher.py
│       ├── backup_service.py
│       ├── browse_service.py
│       ├── completion_service.py
│       ├── delete_candidate_service.py
│       ├── export_service.py
│       ├── filter_service.py
│       ├── galaxy_compute.py
│       ├── galaxy_dispatcher.py
│       ├── galaxy_service.py
│       ├── job_submission_service.py
│       ├── job_worker.py
│       ├── mal_scraper.py
│       ├── media_linking_service.py
│       ├── media_search_service.py
│       ├── media_service.py
│       ├── merge_candidate_service.py
│       ├── merge_detection_service.py
│       ├── progress_reporter.py
│       ├── rating_service.py
│       ├── recommender_audit.py
│       ├── recommender_compute.py
│       ├── recommender_dispatcher.py
│       ├── recommender_service.py
│       ├── relation_classifier.py
│       ├── save_service.py
│       ├── scrape_dispatcher.py
│       ├── seasonal_sweep_dispatcher.py
│       ├── search_service.py
│       ├── spoiler_service.py
│       ├── split_candidate_service.py
│       ├── tag_service.py
│       ├── token_service.py
│       ├── unwanted_media_service.py
│       ├── user_settings_service.py
│       ├── vector_embedding_service.py
│       └── watchlist_service.py
├── frontend/
│   ├── .dockerignore
│   ├── Dockerfile
│   ├── art/
│   │   └── profile_pics/    # PNG originals of the theme pics — not served; convert with the cwebp lines in themes.ts
│   ├── bun.lock
│   ├── bunfig.toml       # holds back freshly published package versions
│   ├── components.json
│   ├── package.json
│   ├── USER_FLOWS.md
│   ├── src/
│   │   ├── app.css
│   │   ├── app.html
│   │   ├── env.ts
│   │   ├── lib/
│   │   │   ├── api.ts
│   │   │   ├── echarts.ts
│   │   │   ├── themes.ts
│   │   │   ├── utils.ts
│   │   │   ├── components/
│   │   │   │   ├── AiringStatusBadge.svelte
│   │   │   │   ├── AnimeShare.svelte
│   │   │   │   ├── ArmIconButton.svelte
│   │   │   │   ├── ArmTextButton.svelte
│   │   │   │   ├── AttributeBadges.svelte
│   │   │   │   ├── AttributeDetailBars.svelte
│   │   │   │   ├── AttributeGrid.svelte
│   │   │   │   ├── AttributeRadar.svelte
│   │   │   │   ├── BackLink.svelte
│   │   │   │   ├── BackupsCard.svelte
│   │   │   │   ├── BrowseCarousel.svelte
│   │   │   │   ├── BrowsePageRows.svelte
│   │   │   │   ├── admin/
│   │   │   │   │   ├── AdminJobsLogTab.svelte
│   │   │   │   │   ├── AdminOverviewTab.svelte
│   │   │   │   │   ├── AnimeUmbrellaCard.svelte
│   │   │   │   │   ├── CompletionStatusCard.svelte
│   │   │   │   │   ├── DismissedDecisionsSection.svelte
│   │   │   │   │   ├── ExpandToggle.svelte
│   │   │   │   │   ├── JobDetailCounters.svelte
│   │   │   │   │   ├── JobDetailHeader.svelte
│   │   │   │   │   ├── MediaChangeCard.svelte
│   │   │   │   │   ├── RecommenderCard.svelte
│   │   │   │   │   ├── RecommenderDriftTable.svelte
│   │   │   │   │   ├── RecommenderPriorsTable.svelte
│   │   │   │   │   ├── RecommenderWatchThrough.svelte
│   │   │   │   │   ├── RegistrationTokensCard.svelte
│   │   │   │   │   ├── SweepTiersCard.svelte
│   │   │   │   │   └── types.ts
│   │   │   │   ├── AttributeSelect.svelte
│   │   │   │   ├── BulkRateDialog.svelte
│   │   │   │   ├── BulkWatchlistDialog.svelte
│   │   │   │   ├── DangerZone.svelte
│   │   │   │   ├── DeleteCandidatesCard.svelte
│   │   │   │   ├── DiscoverTab.svelte
│   │   │   │   ├── DiscoverWheel.svelte
│   │   │   │   ├── DoubleRangeSlider.svelte
│   │   │   │   ├── DownloadProgressBar.svelte
│   │   │   │   ├── EChart.svelte
│   │   │   │   ├── ExpressionText.svelte
│   │   │   │   ├── FilterSheet.svelte
│   │   │   │   ├── GalaxyMap.svelte
│   │   │   │   ├── GalaxyTab.svelte
│   │   │   │   ├── GenreBadges.svelte
│   │   │   │   ├── GenreFilterField.svelte
│   │   │   │   ├── GrainToggle.svelte
│   │   │   │   ├── HeroIconButton.svelte
│   │   │   │   ├── HeroScore.svelte
│   │   │   │   ├── InfoDiashow.svelte
│   │   │   │   ├── InfoTip.svelte
│   │   │   │   ├── JobBell.svelte
│   │   │   │   ├── LoadingScreen.svelte
│   │   │   │   ├── MaintenanceBanner.svelte
│   │   │   │   ├── MediaInfo.svelte
│   │   │   │   ├── MediaShare.svelte
│   │   │   │   ├── MergeCandidatesCard.svelte
│   │   │   │   ├── MoodParticles.svelte
│   │   │   │   ├── MoodReveal.svelte
│   │   │   │   ├── NavBar.svelte
│   │   │   │   ├── Notice.svelte
│   │   │   │   ├── PillToggle.svelte
│   │   │   │   ├── PosterCard.svelte
│   │   │   │   ├── PriorityPicker.svelte
│   │   │   │   ├── RatingCard.svelte
│   │   │   │   ├── RatingNeighbors.svelte
│   │   │   │   ├── RatingsOverview.svelte
│   │   │   │   ├── RatingsOverviewAttributes.svelte
│   │   │   │   ├── RatingsOverviewNotes.svelte
│   │   │   │   ├── RatingsOverviewStats.svelte
│   │   │   │   ├── RatingsOverviewTimeline.svelte
│   │   │   │   ├── ratings/        # /ratings page (list + statistics)
│   │   │   │   │   ├── RatedAnimeCard.svelte
│   │   │   │   │   ├── RatingsActivityChart.svelte
│   │   │   │   │   ├── RatingsAlignmentChart.svelte
│   │   │   │   │   ├── RatingsAttributeAnalysis.svelte
│   │   │   │   │   ├── RatingsBandGrid.svelte
│   │   │   │   │   ├── RatingsFilterBar.svelte
│   │   │   │   │   ├── RatingsListTab.svelte
│   │   │   │   │   ├── RatingsScoreHistogram.svelte
│   │   │   │   │   ├── RatingsStatsTab.svelte
│   │   │   │   │   ├── RatingsTable.svelte
│   │   │   │   │   ├── RatingsTagChart.svelte
│   │   │   │   │   └── types.ts
│   │   │   │   ├── RecommendationDot.svelte
│   │   │   │   ├── RecommendationSettings.svelte
│   │   │   │   ├── RelatedMediaCarousel.svelte
│   │   │   │   ├── RemoveFromWatchlistToggle.svelte
│   │   │   │   ├── ScoreDial.svelte
│   │   │   │   ├── ScorePercentile.svelte
│   │   │   │   ├── ScrollRow.svelte
│   │   │   │   ├── SeeAllResults.svelte
│   │   │   │   ├── SegmentedControl.svelte
│   │   │   │   ├── SessionTimeoutBanner.svelte
│   │   │   │   ├── ShareButton.svelte
│   │   │   │   ├── ShareCard.svelte
│   │   │   │   ├── ShareDialog.svelte
│   │   │   │   ├── SpoilerGuard.svelte
│   │   │   │   ├── SearchBar.svelte
│   │   │   │   ├── SearchInput.svelte
│   │   │   │   ├── SearchLinks.svelte
│   │   │   │   ├── SkeletonMediaInfo.svelte
│   │   │   │   ├── SortControl.svelte
│   │   │   │   ├── SortOptions.svelte
│   │   │   │   ├── SplitCandidatesCard.svelte
│   │   │   │   ├── TabNav.svelte
│   │   │   │   ├── TagBarLabel.svelte
│   │   │   │   ├── TagSelect.svelte
│   │   │   │   ├── Toast.svelte
│   │   │   │   ├── ToastHost.svelte
│   │   │   │   ├── TokenExpiryDialog.svelte
│   │   │   │   ├── Tooltip.svelte
│   │   │   │   ├── TypeToConfirmDialog.svelte
│   │   │   │   ├── VersionFooter.svelte
│   │   │   │   ├── ViewToggle.svelte
│   │   │   │   ├── WatchlistBookmarkButton.svelte
│   │   │   │   ├── WatchlistBookmarkIcon.svelte
│   │   │   │   ├── WatchlistDialog.svelte
│   │   │   │   ├── WatchlistMarker.svelte
│   │   │   │   ├── WatchlistTagSelect.svelte
│   │   │   │   ├── WatchlistTooltipBody.svelte
│   │   │   │   ├── watchlist/       # /watchlist page (list + tag management)
│   │   │   │   │   ├── TagColorPicker.svelte
│   │   │   │   │   ├── WatchlistCard.svelte
│   │   │   │   │   ├── WatchlistFilterBar.svelte
│   │   │   │   │   ├── WatchlistListTab.svelte
│   │   │   │   │   ├── WatchlistPriorityGrid.svelte
│   │   │   │   │   ├── WatchlistStatsTab.svelte
│   │   │   │   │   ├── WatchlistTable.svelte
│   │   │   │   │   └── WatchlistTagsTab.svelte
│   │   │   │   └── ui/           # shadcn-svelte components
│   │   │   │       ├── badge/
│   │   │   │       ├── button/
│   │   │   │       ├── card/
│   │   │   │       ├── checkbox/
│   │   │   │       ├── command/
│   │   │   │       ├── dialog/
│   │   │   │       ├── dropdown-menu/
│   │   │   │       ├── input/
│   │   │   │       ├── input-group/
│   │   │   │       ├── label/
│   │   │   │       ├── popover/
│   │   │   │       ├── progress/
│   │   │   │       ├── select/
│   │   │   │       ├── separator/
│   │   │   │       ├── sheet/
│   │   │   │       ├── slider/
│   │   │   │       ├── textarea/
│   │   │   │       └── tooltip/
│   │   │   ├── stores/
│   │   │   │   ├── _bumpStore.ts
│   │   │   │   ├── adminJobsFilter.ts
│   │   │   │   ├── auth.ts
│   │   │   │   ├── bell-session.ts
│   │   │   │   ├── browseRefinements.ts
│   │   │   │   ├── browseRows.ts
│   │   │   │   ├── connection.ts
│   │   │   │   ├── downloads.ts
│   │   │   │   ├── filterOptions.ts
│   │   │   │   ├── galaxyView.ts
│   │   │   │   ├── genres.ts
│   │   │   │   ├── jobs.ts
│   │   │   │   ├── maintenance.ts
│   │   │   │   ├── persistedFilter.ts
│   │   │   │   ├── ratingCoverage.ts
│   │   │   │   ├── ratingScores.ts
│   │   │   │   ├── ratingsFilter.ts
│   │   │   │   ├── spoilerVisibility.ts
│   │   │   │   ├── tags.ts
│   │   │   │   ├── toast.ts
│   │   │   │   ├── userSettings.ts
│   │   │   │   ├── watchlist.ts
│   │   │   │   └── watchlistFilter.ts
│   │   │   ├── styles/
│   │   │   │   └── classes.ts
│   │   │   ├── types/
│   │   │   │   └── api.ts
│   │   │   └── utils/
│   │   │       ├── arm.svelte.ts
│   │   │       ├── chartColors.ts
│   │   │       ├── backupStatus.ts
│   │   │       ├── chartTheme.ts
│   │   │       ├── clickThrough.ts
│   │   │       ├── color.ts
│   │   │       ├── curationQueue.svelte.ts
│   │   │       ├── discoverMoods.ts
│   │   │       ├── download.ts
│   │   │       ├── downloadProgress.svelte.ts
│   │   │       ├── filterLifecycle.ts
│   │   │       ├── formatString.ts
│   │   │       ├── galaxy.ts
│   │   │       ├── getSeason.ts
│   │   │       ├── hugLines.ts
│   │   │       ├── jobBadges.ts
│   │   │       ├── jobHealth.ts
│   │   │       ├── jobSummary.ts
│   │   │       ├── mediaChangeSort.ts
│   │   │       ├── moodReveal.ts
│   │   │       ├── navigation.ts
│   │   │       ├── poll.svelte.ts
│   │   │       ├── ratingAttributes.ts
│   │   │       ├── ratingCoverage.ts
│   │   │       ├── ratingLimits.ts
│   │   │       ├── ratingNeighbors.ts
│   │   │       ├── ratingStats.ts
│   │   │       ├── recommendation.ts
│   │   │       ├── recommenderAudit.ts
│   │   │       ├── relations.ts
│   │   │       ├── resumeSession.ts
│   │   │       ├── returnTo.ts
│   │   │       ├── scrollFocus.ts
│   │   │       ├── search.ts
│   │   │       ├── sessionTimeout.ts
│   │   │       ├── shareContent.ts
│   │   │       ├── shareImage.ts
│   │   │       ├── spoilerFrontier.ts
│   │   │       ├── watchlist.ts
│   │   │       ├── watchlistReady.ts
│   │   │       └── watchlistStats.ts
│   │   ├── routes/
│   │   │   ├── +layout.svelte
│   │   │   ├── +layout.ts
│   │   │   ├── +page.svelte
│   │   │   ├── admin/
│   │   │   │   ├── +page.svelte
│   │   │   │   └── jobs/
│   │   │   │       └── +page.svelte
│   │   │   ├── anime/
│   │   │   │   └── +page.svelte
│   │   │   ├── browse/
│   │   │   │   ├── +page.svelte
│   │   │   │   └── [key]/
│   │   │   │       └── +page.svelte
│   │   │   ├── health/
│   │   │   │   └── +server.ts
│   │   │   ├── library/
│   │   │   │   └── add/
│   │   │   │       └── +page.svelte
│   │   │   ├── login/
│   │   │   │   ├── +page.svelte
│   │   │   │   └── +page.ts
│   │   │   ├── media/
│   │   │   │   └── +page.svelte
│   │   │   ├── ratings/
│   │   │   │   └── +page.svelte
│   │   │   ├── register/
│   │   │   │   ├── +page.svelte
│   │   │   │   └── +page.ts
│   │   │   ├── search/
│   │   │   │   ├── +page.svelte
│   │   │   │   └── all/
│   │   │   │       └── +page.svelte
│   │   │   ├── settings/
│   │   │   │   └── +page.svelte
│   │   │   └── watchlist/
│   │   │       └── +page.svelte
│   │   └── tests/
│   │       ├── setup.ts
│   │       ├── SpoilerGuardTest.svelte
│   │       ├── TooltipLinkTest.svelte
│   │       ├── fixtures/
│   │       │   ├── dates.ts
│   │       │   ├── job.ts
│   │       │   ├── jwt.ts
│   │       │   ├── promise.ts
│   │       │   ├── ratingScoreItem.ts
│   │       │   ├── readiness-cases.json
│   │       │   ├── recommendation.ts
│   │       │   ├── response.ts
│   │       │   ├── searchResults.ts
│   │       │   ├── userSettings.ts
│   │       │   ├── visibility.ts
│   │       │   ├── watchlistItem.ts
│   │       │   └── watchlistOut.ts
│   │       ├── admin-jobs-filter.test.ts
│   │       ├── admin-jobs-poll.test.ts
│   │       ├── api-download.test.ts
│   │       ├── api.test.ts
│   │       ├── app-html.test.ts
│   │       ├── arm.svelte.test.ts
│   │       ├── attribute-aggregate.test.ts
│   │       ├── attribute-detail-bars.test.ts
│   │       ├── attribute-select.test.ts
│   │       ├── auth-store.test.ts
│   │       ├── backup-status.test.ts
│   │       ├── backups-card.test.ts
│   │       ├── browse-carousel.test.ts
│   │       ├── browse-refinements.test.ts
│   │       ├── browse-rows.test.ts
│   │       ├── bulk-watchlist-dialog.test.ts
│   │       ├── chart-theme.test.ts
│   │       ├── click-through.test.ts
│   │       ├── color.test.ts
│   │       ├── completion-status-card.test.ts
│   │       ├── delete-candidates-card.test.ts
│   │       ├── dev-dependencies.test.ts
│   │       ├── discover-moods.test.ts
│   │       ├── dismissed-decisions-section.test.ts
│   │       ├── download-progress.test.ts
│   │       ├── env.test.ts
│   │       ├── filter-lifecycle.test.ts
│   │       ├── format-string.test.ts
│   │       ├── galaxy-view.test.ts
│   │       ├── galaxy.test.ts
│   │       ├── genre-badges.test.ts
│   │       ├── hug-lines.test.ts
│   │       ├── import-specifiers.test.ts
│   │       ├── job-bell.test.ts
│   │       ├── job-detail-counters.test.ts
│   │       ├── job-health.test.ts
│   │       ├── job-summary.test.ts
│   │       ├── layout-guard.test.ts
│   │       ├── library-add.test.ts
│   │       ├── login.test.ts
│   │       ├── maintenance-banner.test.ts
│   │       ├── media-change-sort.test.ts
│   │       ├── media-detail.test.ts
│   │       ├── merge-candidates-card.test.ts
│   │       ├── mood-reveal.test.ts
│   │       ├── navbar.test.ts
│   │       ├── navigation.test.ts
│   │       ├── persisted-filter.test.ts
│   │       ├── poll.svelte.test.ts
│   │       ├── poster-card.test.ts
│   │       ├── rating-attributes.test.ts
│   │       ├── rating-coverage-store.test.ts
│   │       ├── rating-coverage.test.ts
│   │       ├── rating-modal.test.ts
│   │       ├── rating-neighbors.test.ts
│   │       ├── rating-scores-store.test.ts
│   │       ├── rating-stats.test.ts
│   │       ├── recommendation.test.ts
│   │       ├── recommendation-dot.test.ts
│   │       ├── recommender-audit.test.ts
│   │       ├── registration-tokens-card.test.ts
│   │       ├── resume-session.test.ts
│   │       ├── return-to.test.ts
│   │       ├── route-paths.test.ts
│   │       ├── scroll-focus.test.ts
│   │       ├── search-links.test.ts
│   │       ├── search-input.test.ts
│   │       ├── search-utils.test.ts
│   │       ├── searchbar.test.ts
│   │       ├── see-all-results.test.ts
│   │       ├── segmented-control.test.ts
│   │       ├── session-timeout.test.ts
│   │       ├── settings-recommendations.test.ts
│   │       ├── share-card.test.ts
│   │       ├── share-content.test.ts
│   │       ├── share-image.test.ts
│   │       ├── split-candidates-card.test.ts
│   │       ├── spoiler-frontier.test.ts
│   │       ├── spoiler-guard.test.ts
│   │       ├── tag-select.test.ts
│   │       ├── themes.test.ts
│   │       ├── toast.test.ts
│   │       ├── token-expiry-dialog.test.ts
│   │       ├── tooltip.test.ts
│   │       ├── type-to-confirm-dialog.test.ts
│   │       ├── watchlist-bookmark-icon.test.ts
│   │       ├── watchlist-dialog.test.ts
│   │       ├── watchlist-ready.test.ts
│   │       ├── watchlist-stats.test.ts
│   │       └── watchlist-uniform-entries.test.ts
│   ├── static/
│   │   ├── apple-touch-icon.png
│   │   ├── favicon-192x192.png
│   │   ├── favicon-32x32.png
│   │   ├── favicon-512x512.png
│   │   ├── favicon.ico
│   │   ├── phsar_logo_transparent.png
│   │   ├── profile_pics/    # theme character pics as WebP, plus thumbs/ for the settings tiles
│   │   └── robots.txt
│   ├── tsconfig.json
│   └── vite.config.ts
├── alembic/
│   ├── env.py
│   ├── script.py.mako
│   └── versions/         # migration scripts (generated by alembic)
├── alembic.ini
├── pyproject.toml
├── pytest.ini
├── requirements-dev.in     # test + lint tooling pins, never in the image
├── requirements-dev.txt    # its lock
├── requirements-torch.in   # CPU torch pin
├── requirements-torch.txt  # its lock
├── requirements.in         # runtime pins; its header says how to recompile
├── requirements.txt        # its lock
├── uv.toml                 # uv settings every lock shares, read by compile and install
├── scripts/
│   ├── audit_cross_franchise.py
│   ├── audit_relation_backfill.py
│   ├── backfill_seasonal_sweep_parents.py
│   ├── delete_anime_by_title.py
│   ├── find_anime.py
│   ├── inspect_anime_relations.py
│   ├── inspect_jobs.py
│   └── seed_demo_sweep_job.py
└── tests/
    ├── _database.py
    ├── _helpers.py
    ├── conftest.py
    ├── test_database_guard.py
    ├── test_db_engine.py
    ├── test_db_extensions.py
    ├── test_image_builds.py
    ├── test_media_checks.py
    ├── test_migrations.py
    ├── test_readme_schema.py
    ├── test_requirements_locks.py
    ├── routers/
    │   ├── conftest.py
    │   ├── test_admin.py
    │   ├── test_admin_completion.py
    │   ├── test_admin_delete.py
    │   ├── test_admin_galaxy.py
    │   ├── test_admin_nightly.py
    │   ├── test_admin_schedule_recommender.py
    │   ├── test_admin_seasonal.py
    │   ├── test_admin_split.py
    │   ├── test_admin_sweep.py
    │   ├── test_admin_upcoming.py
    │   ├── test_anime_detail.py
    │   ├── test_auth.py
    │   ├── test_browse.py
    │   ├── test_browse_galaxy.py
    │   ├── test_compression.py
    │   ├── test_filters_genres.py
    │   ├── test_filters_options.py
    │   ├── test_filters_token.py
    │   ├── test_health.py
    │   ├── test_jobs.py
    │   ├── test_library.py
    │   ├── test_maintenance.py
    │   ├── test_media_detail.py
    │   ├── test_rating_coverage.py
    │   ├── test_rating_scores.py
    │   ├── test_ratings.py
    │   ├── test_recommender_settings.py
    │   ├── test_request_bounds.py
    │   ├── test_route_paths.py
    │   ├── test_search_anime.py
    │   ├── test_search_anime_filters.py
    │   ├── test_search_anime_uuids.py
    │   ├── test_search_media.py
    │   ├── test_search_ranking.py
    │   ├── test_server_errors.py
    │   ├── test_user_flows_endpoints.py
    │   ├── test_user_settings.py
    │   └── test_watchlist.py
    ├── seeders/
    │   ├── test_browse_seeder.py
    │   ├── test_embedding_backfiller.py
    │   ├── test_relation_backfiller.py
    │   └── test_split_candidate_backfiller.py
    └── services/
        ├── test_anime_service.py
        ├── test_backup_jobs.py
        ├── test_backup_service.py
        ├── test_backup_subprocess_failures.py
        ├── test_base_dao_min_max.py
        ├── test_concurrent_writes.py
        ├── test_curation_row_locks.py
        ├── test_delete_candidate_service.py
        ├── test_discover_draw.py
        ├── test_galaxy_compute.py
        ├── test_galaxy_jobs.py
        ├── test_job_dao.py
        ├── test_job_worker.py
        ├── test_jobs_scrape_index.py
        ├── test_mal_scraper.py
        ├── test_merge_candidate_service.py
        ├── test_merge_detection.py
        ├── test_merge_preservation.py
        ├── test_progress_reporter.py
        ├── test_rating_coverage.py
        ├── test_recommender_audit.py
        ├── test_recommender_compute.py
        ├── test_recommender_service.py
        ├── test_relation_classifier.py
        ├── test_save_service.py
        ├── test_score_percentile.py
        ├── test_search_service.py
        ├── test_seasonal_sweep.py
        ├── test_spoiler_cache_db.py
        ├── test_spoiler_service.py
        ├── test_split_candidate_service.py
        ├── test_tag_service.py
        ├── test_token_service.py
        ├── test_update_sweep.py
        ├── test_user_settings_events.py
        ├── test_vector_embedding_service.py
        ├── test_watch_events_log.py
        ├── test_watchlist_events.py
        └── test_watchlist_service.py
```
</details>

<details>
<summary>Click to see database structure</summary>

<!-- Generated by tests/test_readme_schema.py from the models; edit the models, not this block. -->

<!-- schema:start -->
```mermaid
---
title: Every table but recommendations, user_visible_media also carries created_at, modified_at, uuid
config:
  layout: elk
---
erDiagram
    anime ||--o{ media : "anime_id CASCADE"
    anime ||--o{ merge_candidates : "anime_a_id CASCADE"
    anime ||--o{ merge_candidates : "anime_b_id CASCADE"
    anime ||--o{ recommendation_exposure : "anime_id CASCADE"
    anime ||--o{ recommendation_hot : "anime_id CASCADE"
    anime ||--o{ recommendations : "anime_id CASCADE"
    anime ||--o{ split_candidates : "anime_id CASCADE"
    anime ||--o| anime_completion : "anime_id CASCADE"
    anime ||--o| anime_freshness : "anime_id CASCADE"
    anime ||--o| anime_search : "anime_id CASCADE"
    anime ||--o| galaxy_stars : "anime_id CASCADE"
    browse_carousel ||--o{ carousel_filter_set : "carousel_id CASCADE"
    browse_filter_set ||--o{ carousel_filter_set : "filter_set_id CASCADE"
    galaxy_fits ||--o{ galaxy_groups : "fit_id CASCADE"
    galaxy_groups |o--o{ galaxy_groups : "parent_id CASCADE"
    galaxy_groups ||--o{ galaxy_stars : "region_id CASCADE"
    galaxy_groups ||--o{ galaxy_stars : "sector_id CASCADE"
    genre |o--o{ media_genre : "genre_id CASCADE"
    jobs |o--o{ jobs : "parent_job_id SET NULL"
    media |o--o{ delete_candidates : "media_id SET NULL"
    media |o--o{ media_genre : "media_id CASCADE"
    media |o--o{ media_studio : "media_id CASCADE"
    media ||--o{ ratings : "media_id CASCADE"
    media ||--o{ user_visible_media : "media_id CASCADE"
    media ||--o{ watchlist : "media_id CASCADE"
    media ||--o{ watchlist_events : "media_id CASCADE"
    media ||--o| media_freshness : "media_id CASCADE"
    media ||--o| media_relation_edges : "media_id CASCADE"
    media ||--o| media_search : "media_id CASCADE"
    ratings |o--o{ user_settings : "history_start_rating_id SET NULL"
    ratings ||--o{ watch_events : "media_id CASCADE"
    ratings ||--o{ watch_events : "user_id CASCADE"
    ratings ||--o| rating_search : "rating_id CASCADE"
    studio |o--o{ media_studio : "studio_id CASCADE"
    tag |o--o{ watchlist_events : "tag_id SET NULL"
    tag ||--o{ watchlist : "tag_id CASCADE"
    users |o--o{ anime_completion : "marked_by_user_id SET NULL"
    users |o--o{ jobs : "requested_by_user_id SET NULL"
    users |o--o{ registration_token : "created_by_user_id SET NULL"
    users |o--o{ registration_token : "was_used_for_user_id SET NULL"
    users ||--o{ ratings : "user_id CASCADE"
    users ||--o{ recommendation_exposure : "user_id CASCADE"
    users ||--o{ recommendation_hot : "user_id CASCADE"
    users ||--o{ recommendations : "user_id CASCADE"
    users ||--o{ tag : "user_id CASCADE"
    users ||--o{ user_settings_events : "user_id CASCADE"
    users ||--o{ user_visible_media : "user_id CASCADE"
    users ||--o{ watchlist : "user_id CASCADE"
    users ||--o{ watchlist_events : "user_id CASCADE"
    users ||--o| discover_progress : "user_id CASCADE"
    users ||--o| recommendation_resume : "user_id CASCADE"
    users ||--o| recommendation_state : "user_id CASCADE"
    users ||--o| user_settings : "user_id CASCADE"
    anime {
        integer id PK
        integer mal_id UK
        varchar title
        varchar name_eng
        varchar name_jap
        jsonb other_names
        varchar description
        varchar cover_image
    }
    anime_completion {
        integer id PK
        integer anime_id FK, UK
        integer marked_by_user_id FK
    }
    anime_freshness {
        integer id PK
        integer anime_id FK, UK
        timestamp_with_time_zone last_checked_at
        integer stable_check_count
    }
    anime_search {
        integer id PK
        integer anime_id FK, UK
        vector(384) description_embedding
    }
    browse_carousel {
        integer id PK
        varchar(64) key UK
        varchar(100) title
        jsonb params
        integer see_all_limit
        boolean sortable
    }
    browse_filter_set {
        integer id PK
        varchar(64) key UK
        varchar(50) label
        jsonb params
    }
    carousel_filter_set {
        integer id PK
        integer carousel_id FK
        integer filter_set_id FK
        boolean default_on
        integer position
    }
    delete_candidates {
        integer id PK
        integer media_id FK
        integer mal_id
        varchar title
        varchar name_eng
        varchar name_jap
        varchar(32) detected_by
        deletecandidatestatus status
        boolean blacklisted
    }
    discover_progress {
        integer id PK
        integer user_id FK, UK
        integer spin_count
        date spun_on
        varchar mood
    }
    galaxy_fits {
        integer id PK
        bytea models
        jsonb params
    }
    galaxy_groups {
        integer id PK
        integer fit_id FK
        integer parent_id FK
        integer number
        varchar name
        varchar auto_name
        float x
        float y
    }
    galaxy_stars {
        integer id PK
        integer anime_id FK, UK
        integer sector_id FK
        integer region_id FK
        float x
        float y
        vector(10) z10
        vector features
        float uncertainty
        boolean between
        boolean trained
    }
    genre {
        integer id PK
        varchar(50) name UK
        genretype genre_type
        text description
    }
    jobs {
        integer id PK
        jobkind kind
        jobstatus status
        integer version
        integer requested_by_user_id FK
        integer parent_job_id FK
        jsonb payload
        varchar(64) stage
        integer items_total
        integer items_done
        jsonb result_summary
        varchar error_message
        timestamp_with_time_zone not_before_at
        timestamp_with_time_zone started_at
        timestamp_with_time_zone finished_at
    }
    media {
        integer id PK
        integer anime_id FK
        integer mal_id UK
        varchar mal_url
        varchar title
        varchar name_eng
        varchar name_jap
        jsonb other_names
        mediatype media_type
        relationtype relation_type
        agerating age_rating
        varchar description
        originalsource original_source
        varchar cover_image
        float score
        integer scored_by
        integer episodes
        seasontype anime_season_name
        integer anime_season_year
        varchar airing_status
        date aired_from
        date aired_to
        integer aired_to_year
        varchar duration
        integer duration_seconds
    }
    media_freshness {
        integer id PK
        integer media_id FK, UK
        timestamp_with_time_zone last_checked_at
        integer stable_check_count
    }
    media_genre {
        integer id PK
        integer media_id FK
        integer genre_id FK
    }
    media_relation_edges {
        integer id PK
        integer media_id FK, UK
        jsonb edges
        timestamp_with_time_zone last_fetched_at
    }
    media_search {
        integer id PK
        integer media_id FK, UK
        vector(384) description_embedding
    }
    media_studio {
        integer id PK
        integer media_id FK
        integer studio_id FK
    }
    media_unwanted {
        integer id PK
        integer mal_id UK
        varchar title
        varchar(20) reason
    }
    merge_candidates {
        integer id PK
        integer anime_a_id FK
        integer anime_b_id FK
        float similarity_score
        varchar(32) detected_by
        mergecandidatestatus status
        varchar notes
    }
    rating_search {
        integer id PK
        integer rating_id FK, UK
        vector(384) note_embedding
    }
    ratings {
        integer id PK
        float rating
        integer media_id FK
        integer user_id FK
        varchar(1000) note
        integer episodes_watched
        watchstatus watch_status
        pace pace
        animationquality animation_quality
        threedanimation has_3d_animation
        watchedformat watched_format
        fanservice fan_service
        dialoguequality dialogue_quality
        characterdepth character_depth
        endingtype ending_type
        endingquality ending_quality
        storyquality story_quality
        originality originality
    }
    recommendation_exposure {
        integer id PK
        integer user_id FK
        integer anime_id FK
        integer best_rank
        timestamp_with_time_zone last_seen_at
        boolean open
        recommendation_concept concept
    }
    recommendation_hot {
        integer id PK
        integer user_id FK
        integer anime_id FK
        timestamp_with_time_zone closed_at
        hot_reason[] reasons
        date finale
    }
    recommendation_resume {
        integer id PK
        integer user_id FK, UK
        bytea state
    }
    recommendation_state {
        integer id PK
        integer user_id FK, UK
        varchar inputs_key
        boolean exposed
    }
    recommendations {
        integer id PK
        integer user_id FK
        integer anime_id FK
        integer rank
        recommendation_verdict verdict
        boolean held
        hot_reason[] hot
        recommendation_concept heading
        jsonb lines
    }
    registration_token {
        integer id PK
        varchar token UK
        integer created_by_user_id FK
        roletype role
        integer was_used_for_user_id FK
        timestamp_with_time_zone used_at
        timestamp_with_time_zone expires_on
    }
    split_candidates {
        integer id PK
        integer anime_id FK
        jsonb clusters
        splitcandidatestatus status
        varchar(32) detected_by
        varchar notes
    }
    studio {
        integer id PK
        varchar name UK
    }
    tag {
        integer id PK
        integer user_id FK
        varchar(50) name
        varchar(7) color
        boolean is_default
    }
    user_settings {
        integer id PK
        integer user_id FK, UK
        theme theme
        namelanguage name_language
        defaultsearchview default_search_view
        ratingstep rating_step
        spoilerlevel spoiler_level
        integer history_start_rating_id FK
        hotsetting recommend_hot
    }
    user_settings_events {
        integer id PK
        integer user_id FK
        varchar setting
        jsonb value
        timestamp_with_time_zone at
    }
    user_visible_media {
        integer id PK
        integer user_id FK
        integer media_id FK
    }
    users {
        integer id PK
        varchar username UK
        varchar hashed_password
        roletype role
    }
    watch_events {
        integer id PK
        integer user_id FK
        integer media_id FK
        timestamp_with_time_zone watched_at
        watchstatus status
        integer episodes_watched
    }
    watchlist {
        integer id PK
        integer media_id FK
        integer user_id FK
        integer tag_id FK
        varchar(1000) note
        integer priority
    }
    watchlist_events {
        integer id PK
        integer user_id FK
        integer media_id FK
        watchlist_event_kind kind
        integer priority
        integer tag_id FK
        timestamp_with_time_zone at
    }
```
<!-- schema:end -->
</details>

## Get Started

### Add Credentials for Database and Admin User

Copy the template into place and fill in the real values:

```bash
cp phsar/.env.example phsar/.env
```

[.env.example](.env.example) is the single list of settings. It marks which ones
the app will not start without, states the key-length rule for the two signing
secrets, and carries the rationale for every optional default — so the file you
are editing is also the file that explains itself.

### Use alembic to Safely Migrate Changes

#### Activate vector Extension in Database

After setting up the database, we need to first activate the vector extension in the database. For this, run the command:

```
alembic revision -m "create pgvector extension"
```

Then go to `alembic/versions/<hash value>_create_pgvector_extension.py` and change the `upgrade()` and `downgrade()` functions to:

```
def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS vector;")

def downgrade():
    op.execute("DROP EXTENSION IF EXISTS vector;")
```

Then run the command:

```
alembic upgrade head
```

#### Initial Table creation

After adding the extension, run the following commands to create the tables:

```
alembic revision --autogenerate -m "Initial migration"
alembic upgrade head
```

#### Future Changes

For future changes to the database schemas that you want to do, run the following commands after changing the `app/models/` files:

```
alembic revision --autogenerate -m "Describe change"
alembic upgrade head
```

*Replace `"Describe change"` with actual change description*

*See [alembic](https://alembic.sqlalchemy.org/en/latest/).*

#### Clean the database

Remove the versions saved by alembic and then drop and re-create the database:

```
rm alembic/versions/*.py
docker exec -it anime-postgres psql -U animeuser -d anime_db -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
```

## Run FastAPI App

When first running the FastAPI App, the genre table, admin user, and optional guest user will be seeded. All users get default settings. For running the app, use:

```
uvicorn app.main:app --reload
```

You can now open `http://127.0.0.1:8000` to see if the API is live.

## Run Frontend

Needs bun, and the Node major that `engines.node` in `package.json` sets. From `frontend/`:

```
bun install
bun run dev -- --open
```

*FastAPI and Svelte need to run at the same time in two terminals!*

## Testing

### Backend

```
pytest
pytest -n 4
PHSAR_TEST_DB=dev pytest
```

Which database the suite runs against: [Test Config](../CLAUDE.md#test-config).

### Frontend

```
cd frontend
bun run test
```

## Scheduled jobs

The backend's cron-authed endpoints all share the same `JOBS_CRON_TOKEN` bearer.

**Recommended (one daily task):** point your cron at the combined nightly endpoint. What it enqueues on which night is in [docs/features/jobs.md](../docs/features/jobs.md#scheduling).

```sh
curl -fsS -X POST -H "Authorization: Bearer $JOBS_CRON_TOKEN" \
  "http://localhost:8000/admin/jobs/schedule-nightly?delay_minutes=20"
```

**Ad-hoc endpoints** (same token, kept for force-running one job outside the nightly window):

- `POST /admin/backups/auto` — backup only
- `POST /admin/jobs/schedule-sweep?delay_minutes=N` — `update_sweep` only
- `POST /admin/jobs/schedule-seasonal?delay_minutes=N[&season=Winter&year=2025]` — `seasonal_sweep` only
- `POST /admin/jobs/schedule-upcoming?delay_minutes=N` — `upcoming_sweep` only
- `POST /admin/jobs/schedule-recommender?delay_minutes=N` — `recommender_refresh` only

`delay_minutes` is bound to `[0, 1440]` on every `schedule-*` endpoint, and on a sweep endpoint drives the frontend's maintenance-banner countdown.

## Trouble-shooting

- Check that the database docker container is running!

## License

[PolyForm Noncommercial 1.0.0](../LICENSE) — free for personal, educational, and non-commercial use.
