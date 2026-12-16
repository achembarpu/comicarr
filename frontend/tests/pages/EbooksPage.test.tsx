import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { expect, it, vi } from "vitest";
import EbooksPage from "@/pages/EbooksPage";
import { server } from "../mocks/server";
import { render, screen, waitFor } from "../test-utils";

vi.mock("@/components/series/LibraryTabs", () => ({ default: () => null }));

it("requests an ISBN edition, turns monitoring off, and imports an EPUB", async () => {
  const edition = {
    id: "OL456M",
    title: "Glass Compass",
    isbn: "9780306406157",
    publisher: "Example Press",
    published: "2025",
  };
  const work = {
    id: "OL123W",
    title: edition.title,
    authors: ["Ada Example"],
    edition,
  };
  const book = {
    ...work,
    wanted: true,
    monitored: true,
    available: false,
    message: null,
    download: null,
  };
  let requested = false;
  const requests: unknown[] = [];
  server.use(
    http.get("/api/ebooks", () =>
      HttpResponse.json({ items: requested ? [book] : [], next_offset: null }),
    ),
    http.get("/api/ebooks/search", ({ request }) => {
      expect(new URL(request.url).searchParams.get("q")).toBe(edition.isbn);
      return HttpResponse.json([work]);
    }),
    http.post("/api/ebooks", async ({ request }) => {
      requests.push(await request.json());
      requested = true;
      return HttpResponse.json(book, { status: 201 });
    }),
    http.patch("/api/ebooks/:id", async ({ request }) => {
      const flags = (await request.json()) as { monitored: boolean };
      book.monitored = flags.monitored;
      return HttpResponse.json(book);
    }),
    http.post("/api/ebooks/:id/import", async ({ request }) => {
      expect(request.headers.get("X-Requested-With")).toBe("ComicarrFrontend");
      expect((await request.formData()).get("file")).toMatchObject({
        name: "fixture.epub",
      });
      book.available = true;
      book.wanted = false;
      return HttpResponse.json(book);
    }),
  );

  const user = userEvent.setup();
  render(<EbooksPage />, { route: "/ebooks", useMemoryRouter: true });
  await user.click(screen.getByRole("button", { name: "Find ebooks" }));
  await user.type(
    screen.getByRole("searchbox", { name: "Title, author or ISBN" }),
    edition.isbn,
  );
  await user.click(screen.getByRole("button", { name: "Search Open Library" }));
  await user.click(
    await screen.findByRole("button", { name: "Request ebook" }),
  );
  expect(await screen.findByText("In your library")).toBeTruthy();
  expect(requests).toEqual([{ id: work.id, edition_id: edition.id }]);
  await user.click(screen.getByRole("button", { name: "My ebooks" }));
  await user.click(await screen.findByRole("button", { name: "Manage" }));
  await user.click(screen.getByRole("checkbox", { name: "Monitor" }));
  await waitFor(() =>
    expect(
      screen.getByRole<HTMLInputElement>("checkbox", { name: "Monitor" })
        .checked,
    ).toBe(false),
  );
  await user.upload(
    screen.getByLabelText("Import an EPUB"),
    new File(["synthetic"], "fixture.epub", { type: "application/epub+zip" }),
  );
  expect(
    (await screen.findByRole("link", { name: "EPUB" })).getAttribute("href"),
  ).toBe("/api/ebooks/OL123W/file");
});
