import { C } from "../../../shared/lib/theme";
/**
 * ReviewsTab — existing review list plus a submit-review form (rating +
 * comment). Submitting requires authentication (the server derives
 * `reviewer` from the signed-in user — no client-supplied name).
 * Data: GET /marketplace/listings/{id}/reviews, POST /marketplace/reviews
 */
import { useState, useEffect, useCallback } from "react";
import { useTranslation } from "react-i18next";
import { apiFetch, parseJSON } from "../../../shared/utils/api";
import { useToast } from "../../../contexts/toast";
import { ErrorState } from "../../../shared/ui/StateViews";

interface Review {
  id: string;
  listing_id: string;
  rating: number;
  comment: string | null;
  reviewer: string;
  created_at: number;
}

export function ReviewsTab({ listingId }: { listingId: string }) {
  const { t } = useTranslation("marketplace");
  const toast = useToast();
  const [reviews, setReviews] = useState<Review[] | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [rating, setRating] = useState(5);
  const [comment, setComment] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await apiFetch(`/marketplace/listings/${listingId}/reviews`);
      if (!r.ok) throw new Error();
      const d = await parseJSON<Review[]>(r, "reviews");
      setReviews(d);
      setLoadError(false);
    } catch {
      setLoadError(true);
    }
  }, [listingId]);

  // Reset while switching listings — render-time state adjustment.
  const [prevListingId, setPrevListingId] = useState(listingId);
  if (prevListingId !== listingId) { setPrevListingId(listingId); setReviews(null); setLoadError(false); }

  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  const submit = async () => {
    setSubmitting(true);
    try {
      const r = await apiFetch(`/marketplace/reviews`, {
        method: "POST",
        body: JSON.stringify({ listing_id: listingId, rating, comment: comment || null }),
      });
      if (!r.ok) {
        const body = await r.json().catch(() => ({}));
        if (r.status === 401) throw new Error(t("reviews.toastSignIn"));
        throw new Error(body?.detail ?? t("reviews.toastFailed"));
      }
      setComment("");
      toast(t("reviews.toastSubmitted"), "ok");
      await load();
    } catch (e) {
      toast(e instanceof Error ? e.message : t("reviews.toastFailed"), "err");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div style={{ display: "flex", gap: 8, alignItems: "center", border: "1px solid var(--border)", borderRadius: 10, padding: 10 }}>
        <select
          value={rating}
          onChange={e => setRating(Number(e.target.value))}
          style={{
            background: "var(--bg-base)", border: "1px solid var(--border)", borderRadius: 6,
            color: "var(--t1)", fontSize: 12, padding: "4px 6px",
          }}
        >
          {[5, 4, 3, 2, 1].map(n => <option key={n} value={n}>{"★".repeat(n)}</option>)}
        </select>
        <input
          value={comment}
          onChange={e => setComment(e.target.value)}
          placeholder={t("reviews.placeholder")}
          style={{
            flex: 1, background: "var(--bg-base)", border: "1px solid var(--border)", borderRadius: 6,
            color: "var(--t1)", fontSize: 12, padding: "6px 10px", fontFamily: "inherit", outline: "none",
          }}
        />
        <button
          onClick={() => void submit()}
          disabled={submitting}
          style={{
            padding: "6px 14px", borderRadius: 6, border: "none", cursor: submitting ? "wait" : "pointer",
            background: "linear-gradient(135deg,var(--accent),var(--teal))", color: "var(--on-accent)", fontSize: 12, fontWeight: 600,
          }}
        >
          {submitting ? "…" : t("reviews.submit")}
        </button>
      </div>

      {loadError ? (
        <ErrorState compact message={t("reviews.loadFailed")} onRetry={() => void load()} />
      ) : reviews === null ? (
        <div style={{ fontSize: 12, color: "var(--t4)" }}>{t("reviews.loading")}</div>
      ) : reviews.length === 0 ? (
        <div style={{ fontSize: 12, color: "var(--t4)" }}>{t("reviews.empty")}</div>
      ) : (
        reviews.map(rv => (
          <div key={rv.id} style={{ borderTop: "1px solid var(--border)", paddingTop: 8 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <span style={{ fontSize: 12, color: C.amber }}>
                {"★".repeat(Math.round(rv.rating))}{"☆".repeat(5 - Math.round(rv.rating))}
              </span>
              <span style={{ fontSize: 11, color: "var(--t4)" }}>{rv.reviewer}</span>
            </div>
            {rv.comment && <p style={{ fontSize: 12, color: "var(--t3)", margin: "4px 0 0" }}>{rv.comment}</p>}
          </div>
        ))
      )}
    </div>
  );
}
