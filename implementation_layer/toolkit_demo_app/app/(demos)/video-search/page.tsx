"use client";

import { apiFetch } from "@/lib/api-client";
import { EmptyStateCard } from "@/components/demo/result-card";
import { FeedbackButton } from "@/components/feedback";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";
import { DemoPageHeader } from "@/components/demo/demo-page-header";
import {
  AlertCircle,
  Clock,
  Film,
  Loader2,
  Play,
  Search,
  Sparkles,
  Type,
  Video,
  Volume2,
  Zap,
} from "lucide-react";
import { motion, useReducedMotion } from "motion/react";
import { useCallback, useEffect, useRef, useState } from "react";
import toast from "react-hot-toast";

interface SearchResult {
  text: string;
  video_title: string;
  video_id: string;
  start_seconds: number;
  end_seconds: number;
  timestamp: string;
  score: number;
}

interface VideoInfo {
  video_id: string;
  video_title: string;
  segment_count: number;
}

interface StatusInfo {
  database_connected: boolean;
  total_segments: number;
  total_videos: number;
  embedding_model: string;
}

/** A result's score against the best one: it ranks, it is no measure of relevance. */
function formatMatchScore(score: number, topScore: number): string {
  if (score <= 0 || topScore <= 0) return "";
  const percent = Math.max(1, Math.round((score / topScore) * 100));
  return percent === 100 ? "Best match" : `${percent}% of the best match`;
}

const SEARCH_TYPE_INFO: Record<
  string,
  { icon: typeof Zap; label: string; desc: string }
> = {
  hybrid: {
    icon: Zap,
    label: "Hybrid",
    desc: "Combines AI understanding with keyword matching for best results.",
  },
  semantic: {
    icon: Sparkles,
    label: "AI meaning",
    desc: "AI finds results by meaning — useful when you don't remember the exact words.",
  },
  keyword: {
    icon: Type,
    label: "Exact words",
    desc: "Classic keyword search — finds the exact words you type.",
  },
};

export default function VideoSearchPage() {
  const [query, setQuery] = useState("");
  const [searchType, setSearchType] = useState("hybrid");
  const [videoFilter, setVideoFilter] = useState<string>("all");
  const [results, setResults] = useState<SearchResult[]>([]);
  const [isSearching, setIsSearching] = useState(false);
  const [hasSearched, setHasSearched] = useState(false);

  const [videos, setVideos] = useState<VideoInfo[]>([]);
  const [status, setStatus] = useState<StatusInfo | null>(null);
  const [backendError, setBackendError] = useState<string | null>(null);
  const [statusLoading, setStatusLoading] = useState(true);
  const [playerOpen, setPlayerOpen] = useState(false);
  const [playingVideo, setPlayingVideo] = useState<{
    url: string;
    title: string;
    timestamp: string;
    startSeconds: number;
  } | null>(null);
  const [loadingVideoId, setLoadingVideoId] = useState<string | null>(null);
  const [videoLoading, setVideoLoading] = useState(true);
  const [thumbnails, setThumbnails] = useState<Record<string, string>>({});
  const [thumbnailFailures, setThumbnailFailures] = useState<
    Record<string, true>
  >({});

  const searchInputRef = useRef<HTMLInputElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const prefersReducedMotion = useReducedMotion();

  useEffect(() => {
    fetchStatus();
    fetchVideos();
  }, []);

  useEffect(() => {
    if (hasSearched && query.trim()) {
      handleSearch();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchType, videoFilter]);

  useEffect(() => {
    const videoIds = [...new Set(results.map((result) => result.video_id))];
    const pendingIds = videoIds.filter(
      (videoId) => !thumbnails[videoId] && !thumbnailFailures[videoId],
    );

    if (pendingIds.length === 0) return;

    let cancelled = false;

    for (const videoId of pendingIds) {
      apiFetch(`/api/video-search/videos/${videoId}/thumbnail`)
        .then(async (response) => {
          if (!response.ok) {
            if (!cancelled && response.status === 404) {
              setThumbnailFailures((prev) => ({ ...prev, [videoId]: true }));
              return;
            }
            throw new Error("Thumbnail request failed");
          }

          const data = await response.json();
          if (!cancelled && data?.url) {
            setThumbnails((prev) => ({ ...prev, [videoId]: data.url }));
          }
        })
        .catch(() => {
          if (!cancelled) {
            setThumbnailFailures((prev) => ({ ...prev, [videoId]: true }));
          }
        });
    }

    return () => {
      cancelled = true;
    };
  }, [results, thumbnailFailures, thumbnails]);

  async function fetchStatus() {
    setStatusLoading(true);
    try {
      const res = await apiFetch("/api/video-search/status");
      if (!res.ok) throw new Error("Backend unreachable");
      setStatus(await res.json());
      setBackendError(null);
    } catch {
      setStatus(null);
      setBackendError("Backend unreachable");
    } finally {
      setStatusLoading(false);
    }
  }

  async function fetchVideos() {
    try {
      const res = await apiFetch("/api/video-search/videos");
      if (res.ok) {
        setVideos(await res.json());
      } else {
        setVideos([]);
      }
    } catch {
      setVideos([]);
    }
  }

  const handleSearch = useCallback(async () => {
    if (!query.trim() || isSearching) return;

    setIsSearching(true);
    setHasSearched(true);

    try {
      const formData = new FormData();
      formData.append("query", query);
      formData.append("top_k", "10");
      formData.append("search_type", searchType);
      if (videoFilter && videoFilter !== "all") {
        formData.append("video_id", videoFilter);
      }

      const res = await apiFetch("/api/video-search/search", {
        method: "POST",
        body: formData,
      });

      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: "Search failed" }));
        throw new Error(err.detail || "Search failed");
      }

      const data = await res.json();
      setResults(data.results || []);

      if (data.results?.length === 0) {
        toast("No results found. Try a different query.", { icon: "🔍" });
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Search failed");
      setResults([]);
    } finally {
      setIsSearching(false);
    }
  }, [isSearching, query, searchType, videoFilter]);

  async function handleResultClick(result: SearchResult) {
    const key = `${result.video_id}-${result.start_seconds}`;
    setLoadingVideoId(key);

    try {
      const res = await apiFetch(
        `/api/video-search/videos/${result.video_id}/play`,
      );
      if (!res.ok) {
        const detail = await res
          .json()
          .catch(() => ({ detail: "Playback failed" }));
        throw new Error(
          res.status === 404
            ? "This video's media is missing from storage."
            : detail.error || detail.detail || "Failed to get playback URL",
        );
      }

      const data = await res.json();
      setVideoLoading(true);
      setPlayingVideo({
        url: data.url,
        title: result.video_title,
        timestamp: result.timestamp,
        startSeconds: result.start_seconds,
      });
      setPlayerOpen(true);
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : "Video playback failed",
      );
    } finally {
      setLoadingVideoId(null);
    }
  }

  function handleKeyDown(e: React.KeyboardEvent) {
    if (e.key === "Enter") handleSearch();
  }

  const topScore = results.reduce(
    (maxScore, result) => Math.max(maxScore, result.score),
    0,
  );
  const activeSearchType = SEARCH_TYPE_INFO[searchType];
  const ActiveSearchIcon = activeSearchType.icon;

  return (
    <>
      <motion.div
        initial={prefersReducedMotion ? false : { opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: prefersReducedMotion ? 0 : 0.4 }}
        className="mx-auto max-w-4xl"
      >
        <DemoPageHeader
          icon={Video}
          iconClassName="text-primary h-8 w-8"
          title="Semantic Video Search"
          description="Search indexed videos in plain language and jump to the moment that answers"
        />

        {statusLoading ? (
          <div className="mb-6 flex items-center gap-2 text-sm">
            <Loader2 className="text-muted-foreground h-4 w-4 animate-spin" />
            <span className="text-muted-foreground">Connecting...</span>
          </div>
        ) : status ? (
          <div className="mb-6 flex items-center gap-2 text-sm">
            <span
              className={cn(
                "inline-block h-2 w-2 rounded-full",
                status.database_connected ? "bg-green-500" : "bg-red-500",
              )}
            />
            <span className="text-muted-foreground">
              {status.database_connected
                ? `${status.total_videos} videos, ${status.total_segments} segments indexed`
                : "Database not connected"}
            </span>
          </div>
        ) : null}

        {backendError && (
          <Card className="border-destructive/20 bg-destructive/5 mb-6">
            <CardContent className="flex items-start gap-3 pt-6">
              <AlertCircle className="text-destructive mt-0.5 h-5 w-5 shrink-0" />
              <div>
                <p className="text-destructive font-medium">
                  Video search is not available right now
                </p>
                <p className="text-muted-foreground text-sm">
                  The demo&apos;s server did not answer. Reload the page in a
                  moment.
                </p>
              </div>
            </CardContent>
          </Card>
        )}

        {status && !status.database_connected && (
          <Card className="mb-6 border-amber-200 bg-amber-50 dark:border-amber-900 dark:bg-amber-950/20">
            <CardContent className="flex items-start gap-3 pt-6">
              <AlertCircle className="mt-0.5 h-5 w-5 shrink-0 text-amber-500" />
              <div>
                <p className="font-medium text-amber-800 dark:text-amber-200">
                  Database not configured
                </p>
                <p className="text-sm text-amber-700 dark:text-amber-300">
                  Set `DATABASE_URL` to connect to PostgreSQL with pgvector.
                </p>
              </div>
            </CardContent>
          </Card>
        )}

        <div className="space-y-6">
          <Card className="shadow-md">
            <CardContent className="pt-6">
              <div className="flex gap-2">
                <div className="relative flex-1">
                  <Label htmlFor="video-search-query" className="sr-only">
                    Search query
                  </Label>
                  <Search className="text-muted-foreground pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2" />
                  <Input
                    id="video-search-query"
                    name="query"
                    ref={searchInputRef}
                    placeholder="Search videos"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    onKeyDown={handleKeyDown}
                    className="border-border/85 bg-card h-12 pl-10 text-base shadow-sm"
                    autoComplete="off"
                    disabled={!statusLoading && !status?.database_connected}
                  />
                </div>
                <Button
                  size="lg"
                  aria-label="Run video search"
                  onClick={handleSearch}
                  disabled={
                    isSearching ||
                    !query.trim() ||
                    (!statusLoading && !status?.database_connected)
                  }
                  className="h-12 gap-2 px-5"
                >
                  {isSearching ? (
                    <>
                      <Loader2 className="h-4 w-4 animate-spin" />
                      Searching
                    </>
                  ) : (
                    <>
                      <Search className="h-4 w-4" />
                      Search
                    </>
                  )}
                </Button>
              </div>

              <div className="mt-4 space-y-3">
                <Tabs value={searchType} onValueChange={setSearchType}>
                  <div className="flex flex-wrap items-end gap-4">
                    <div className="w-full space-y-1.5 sm:w-auto">
                      <Label className="text-muted-foreground text-xs font-normal">
                        Search style
                      </Label>
                      <TabsList className="bg-muted border-border flex h-auto w-full rounded-xl border p-1 sm:w-fit">
                        {Object.entries(SEARCH_TYPE_INFO).map(
                          ([key, { icon: Icon, label }]) => (
                            <TabsTrigger
                              key={key}
                              value={key}
                              className="data-[state=active]:bg-background data-[state=active]:border-border h-auto flex-1 gap-1.5 rounded-lg border border-transparent px-2 py-2 whitespace-nowrap data-[state=active]:shadow-sm sm:flex-none sm:px-3"
                            >
                              <Icon className="hidden h-3.5 w-3.5 shrink-0 sm:block" />
                              <span className="text-sm font-medium">
                                {label}
                              </span>
                            </TabsTrigger>
                          ),
                        )}
                      </TabsList>
                    </div>

                    {videos.length > 0 && (
                      <div className="space-y-1.5">
                        <Label className="text-muted-foreground text-xs font-normal">
                          Video scope
                        </Label>
                        <Select
                          value={videoFilter}
                          onValueChange={setVideoFilter}
                        >
                          <SelectTrigger
                            aria-label="Filter by Video"
                            className={cn(
                              "border-border/85 bg-card h-10 w-55 shadow-sm",
                              videoFilter !== "all" &&
                                "border-primary/40 bg-primary/5 text-foreground",
                            )}
                          >
                            <SelectValue placeholder="All videos" />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value="all">All videos</SelectItem>
                            {videos.map((video) => (
                              <SelectItem
                                key={video.video_id}
                                value={video.video_id}
                              >
                                {video.video_title.length > 35
                                  ? `${video.video_title.slice(0, 35)}…`
                                  : video.video_title}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </div>
                    )}
                  </div>
                </Tabs>

                <p className="text-muted-foreground text-xs">
                  <ActiveSearchIcon className="mr-1 inline h-3 w-3" />
                  {activeSearchType.desc}
                </p>
              </div>
            </CardContent>
          </Card>

          {isSearching && (
            <div className="flex items-center justify-center py-12">
              <Loader2 className="text-muted-foreground h-8 w-8 animate-spin" />
            </div>
          )}

          {!isSearching && results.length > 0 && (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-3 pl-1">
                <p className="text-muted-foreground text-sm font-medium">
                  {results.length} result{results.length !== 1 ? "s" : ""} found
                </p>
              </div>

              {results.map((result, index) => {
                const key = `${result.video_id}-${result.start_seconds}`;
                const isLoading = loadingVideoId === key;
                const thumbnailUrl = thumbnails[result.video_id];

                return (
                  <motion.div
                    key={`${key}-${index}`}
                    initial={
                      prefersReducedMotion ? false : { opacity: 0, y: 10 }
                    }
                    animate={{ opacity: 1, y: 0 }}
                    transition={{
                      delay: prefersReducedMotion ? 0 : index * 0.04,
                    }}
                  >
                    <button
                      type="button"
                      className={cn(
                        "group bg-card hover:border-primary/40 focus-visible:ring-ring/50 w-full cursor-pointer rounded-lg border text-left transition-all hover:shadow-md focus-visible:ring-[3px] focus-visible:outline-none",
                        isLoading && "border-primary/30 opacity-80",
                      )}
                      onClick={() => handleResultClick(result)}
                    >
                      <CardContent className="flex items-start gap-4 py-4">
                        <div
                          className={cn(
                            "bg-muted relative h-16 w-24 shrink-0 overflow-hidden rounded-md",
                            isLoading && "opacity-80",
                          )}
                        >
                          {thumbnailUrl ? (
                            <img
                              src={thumbnailUrl}
                              alt={`Thumbnail for ${result.video_title}`}
                              width={96}
                              height={64}
                              loading="lazy"
                              className="h-full w-full object-cover"
                              onError={() => {
                                setThumbnailFailures((prev) => ({
                                  ...prev,
                                  [result.video_id]: true,
                                }));
                                setThumbnails((prev) => {
                                  const next = { ...prev };
                                  delete next[result.video_id];
                                  return next;
                                });
                              }}
                            />
                          ) : thumbnailFailures[result.video_id] ? (
                            <div className="from-muted to-muted/70 flex h-full w-full flex-col items-center justify-center gap-1 bg-gradient-to-br px-2 text-center">
                              <Video className="text-muted-foreground h-5 w-5" />
                              <span className="text-muted-foreground/80 line-clamp-2 text-[10px] font-medium">
                                No preview
                              </span>
                            </div>
                          ) : (
                            <div className="bg-muted h-full w-full animate-pulse" />
                          )}

                          <div className="absolute inset-0 flex items-center justify-center bg-black/20 opacity-0 transition-opacity group-hover:opacity-100">
                            {isLoading ? (
                              <Loader2 className="h-5 w-5 animate-spin text-white" />
                            ) : (
                              <Play className="h-5 w-5 text-white drop-shadow" />
                            )}
                          </div>
                        </div>

                        <div className="min-w-0 flex-1">
                          <div className="mb-1.5 flex flex-wrap items-center gap-2">
                            <span className="truncate text-sm font-semibold">
                              {result.video_title}
                            </span>
                            <span className="text-muted-foreground flex shrink-0 items-center gap-1 font-mono text-xs">
                              <Clock className="h-3 w-3" />
                              {result.timestamp}
                            </span>
                            <span className="text-muted-foreground shrink-0 text-xs">
                              {formatMatchScore(result.score, topScore)}
                            </span>
                          </div>
                          <p className="text-muted-foreground line-clamp-2 text-sm leading-relaxed">
                            {result.text}
                          </p>
                        </div>
                      </CardContent>
                    </button>
                  </motion.div>
                );
              })}
            </div>
          )}

          {!isSearching && hasSearched && results.length === 0 && (
            <EmptyStateCard message="No results found. Try a different wording, another search style, or narrow the search to one video." />
          )}

          {!hasSearched &&
            !isSearching &&
            (statusLoading || status?.database_connected) && (
              <motion.div
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                transition={{ delay: 0.2 }}
                className="space-y-4"
              >
                <div className="text-muted-foreground flex items-center justify-center gap-2 py-4 text-sm">
                  <Search className="h-4 w-4 opacity-40" />
                  <span>
                    Try searches like &ldquo;tekoäly työelämässä&rdquo;,
                    &ldquo;kielitaito&rdquo;, or &ldquo;johtaminen&rdquo;
                  </span>
                </div>

                {videos.length > 0 && (
                  <Card>
                    <CardHeader className="pb-3">
                      <CardTitle className="flex items-center gap-2 text-base">
                        <Film className="h-4 w-4" />
                        Indexed videos
                      </CardTitle>
                      <CardDescription>
                        Select a video to search only within it.
                      </CardDescription>
                    </CardHeader>
                    <CardContent>
                      {/* minmax(0, 1fr): a long title wraps instead of widening the page on a phone. */}
                      <div className="grid grid-cols-[minmax(0,1fr)] gap-2">
                        {videos.map((video) => (
                          <button
                            key={video.video_id}
                            className="hover:bg-muted/50 flex min-w-0 items-center justify-between rounded-lg px-3 py-2.5 text-left transition-colors"
                            onClick={() => {
                              setVideoFilter(video.video_id);
                              setQuery("");
                              searchInputRef.current?.focus();
                            }}
                          >
                            <div className="flex min-w-0 items-center gap-3">
                              <div className="bg-muted flex h-8 w-8 shrink-0 items-center justify-center rounded-md">
                                <Video className="text-muted-foreground h-4 w-4" />
                              </div>
                              <span className="line-clamp-2 text-sm font-medium">
                                {video.video_title}
                              </span>
                            </div>
                            <span className="text-muted-foreground ml-2 shrink-0 text-xs">
                              {video.segment_count} segments
                            </span>
                          </button>
                        ))}
                      </div>
                    </CardContent>
                  </Card>
                )}
              </motion.div>
            )}

          <FeedbackButton demoType="video-search" />
        </div>

        <Dialog
          open={playerOpen}
          onOpenChange={(open) => {
            setPlayerOpen(open);
            if (!open) {
              setVideoLoading(true);
              setPlayingVideo(null);
            }
          }}
        >
          <DialogContent className="max-h-[90vh] overflow-hidden p-0 sm:max-w-4xl lg:max-w-5xl">
            <DialogHeader className="px-6 pt-6 pb-0">
              <DialogTitle className="pr-8 text-base leading-snug">
                {playingVideo?.title}
              </DialogTitle>
              <DialogDescription asChild>
                {playingVideo?.timestamp ? (
                  <p className="text-muted-foreground text-sm">
                    Playing from {playingVideo.timestamp}
                  </p>
                ) : (
                  <p className="sr-only">Video player</p>
                )}
              </DialogDescription>
            </DialogHeader>
            <div className="px-6 pt-4 pb-6">
              {playingVideo && (
                <div className="relative overflow-hidden rounded-lg bg-black">
                  {videoLoading && (
                    <div className="absolute inset-0 z-10 flex items-center justify-center bg-black/80">
                      <Loader2 className="h-8 w-8 animate-spin text-white/60" />
                    </div>
                  )}
                  <video
                    ref={videoRef}
                    key={playingVideo.url}
                    controls
                    autoPlay
                    muted
                    src={playingVideo.url}
                    className="aspect-video w-full"
                    onLoadedMetadata={() => {
                      setVideoLoading(false);
                      const video = videoRef.current;
                      if (video && playingVideo.startSeconds > 0) {
                        video.currentTime = playingVideo.startSeconds;
                        video.play().catch(() => {});
                      }
                    }}
                    onError={() => {
                      setVideoLoading(false);
                      toast.error(
                        "Playback failed. Media could not be loaded.",
                      );
                    }}
                  />
                </div>
              )}
              <p className="text-muted-foreground/50 mt-2 flex items-center gap-1 text-xs">
                <Volume2 className="h-3 w-3" />
                Video starts muted for autoplay. Click the speaker icon to
                unmute.
              </p>
            </div>
          </DialogContent>
        </Dialog>
      </motion.div>
    </>
  );
}
