import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AiReviewButton, AiReviewCard } from "@/components/paper/AiReviewCard";
import { api } from "@/lib/api/client";

const review = { review_id: "r", symbol: "AAA", as_of: "2026-11-20", model: "m", prompt_version: "v1", direction: "up" as const, confidence: 58, horizon_days: 5, summary: "Trend up.", reasons: ["a"], risks: ["b"], would_change_mind: ["c"], probs: { up: 58, sideways: 27, down: 15 }, created_at: "x", cached: false };
const record = { model: "m", reviews: 1, scored: 3, hits: 2, hit_rate_pct: 66.7, by_confidence: [], unproven: true, needed: 100 };
const mount = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><AiReviewCard symbol="AAA" /></QueryClientProvider>);

describe("AI review card", () => {
  it("shows nothing when the feature is off", async () => {
    vi.spyOn(api, "aiReview").mockResolvedValue({ enabled: false, model: null, review: null, record: null });
    const { container } = mount();
    await waitFor(() => expect(api.aiReview).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
  it("asks on request, then shows the call, the model's own confidence and the unproven record", async () => {
    vi.spyOn(api, "aiReview").mockResolvedValue({ enabled: true, model: "m", review: null, record });
    const ask = vi.spyOn(api, "aiAsk").mockResolvedValue(review);
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "AI review" }));
    await waitFor(() => expect(ask).toHaveBeenCalledWith("AAA"));
    vi.spyOn(api, "aiReview").mockResolvedValue({ enabled: true, model: "m", review, record });
  });
  it("shows a stored review with its caveat", async () => {
    vi.spyOn(api, "aiReview").mockResolvedValue({ enabled: true, model: "m", review, record });
    mount();
    expect(await screen.findByText(/AI: Rise in 5 sessions/)).toBeInTheDocument();
    expect(screen.getByText("Fall 15% · Sideways 27% · Rise 58%")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "why" }));
    expect(screen.getByText(/Unproven: 3 of 100/)).toBeInTheDocument();
  });
  it("the orders-table button asks, and is gone once the stock has a review", async () => {
    vi.spyOn(api, "aiReview").mockResolvedValue({ enabled: true, model: "m", review: null, record });
    const ask = vi.spyOn(api, "aiAsk").mockResolvedValue(review);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { container } = render(<QueryClientProvider client={client}><AiReviewButton symbol="AAA" /><AiReviewCard symbol="AAA" withButton={false} /></QueryClientProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "AI review of AAA" }));
    await waitFor(() => expect(ask).toHaveBeenCalledWith("AAA"));
    vi.spyOn(api, "aiReview").mockResolvedValue({ enabled: true, model: "m", review, record });
    await client.invalidateQueries({ queryKey: ["ai-review", "AAA"] });
    expect(await screen.findByText(/AI: Rise in 5 sessions/)).toBeInTheDocument();
    expect(container.querySelector("button[aria-label='AI review of AAA']")).toBeNull();
  });
});
