import { Routes, Route } from "react-router-dom";
import SearchPage from "@/pages/SearchPage";
import EbookDetailPage from "@/pages/EbookDetailPage";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { expect, it, vi } from "vitest";
import EbooksPage from "@/pages/EbooksPage";
import { server } from "../mocks/server";
import { render, screen, waitFor } from "../test-utils";

vi.mock("@/components/series/LibraryTabs", () => ({ default: () => null }));

function renderLibrary() {
  render(
    <Routes>
      <Route path="/ebooks" element={<EbooksPage />} />
      <Route path="/import/ebooks" element={<EbooksPage />} />
      <Route path="/ebooks/:bookId" element={<EbookDetailPage />} />
      <Route path="/search" element={<SearchPage />} />
    </Routes>,
    { route: "/ebooks", useMemoryRouter: true },
  );
}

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
    http.get("/api/ebooks/editions/:id", () => HttpResponse.json([edition])),
    http.get("/api/ebooks/" + book.id, () => HttpResponse.json(book)),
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
  renderLibrary();
  await user.click(screen.getByRole("link", { name: "Add ebook" }));
  await user.type(
    screen.getByRole("textbox", { name: "Search ebooks" }),
    edition.isbn,
  );
  await user.click(screen.getByRole("button", { name: "Search" }));
  await user.click(
    await screen.findByRole("button", { name: "Add Glass Compass" }),
  );
  await user.click(
    await screen.findByRole("button", { name: "Request ebook" }),
  );
  expect(await screen.findByText("In library")).toBeTruthy();
  expect(requests).toEqual([{ id: work.id, edition_id: edition.id }]);
  await user.click(
    await screen.findByRole("link", { name: "Open Glass Compass" }),
  );
  await user.click(await screen.findByRole("checkbox", { name: "Monitor" }));
  await waitFor(() =>
    expect(
      screen
        .getByRole("checkbox", { name: "Monitor" })
        .getAttribute("aria-checked"),
    ).toBe("false"),
  );
  await user.upload(
    screen.getByLabelText("Import an EPUB"),
    new File(["synthetic"], "fixture.epub", { type: "application/epub+zip" }),
  );
  expect(
    (await screen.findByRole("link", { name: "Download EPUB" })).getAttribute(
      "href",
    ),
  ).toBe("/api/ebooks/OL123W/file");
});

it("reviews uploaded EPUBs then imports explicitly selected files", async () => {
  const digest = "a".repeat(64);
  server.use(
    http.get("/api/ebooks", () =>
      HttpResponse.json({ items: [], next_offset: null }),
    ),
    http.post("/api/ebooks/files/preview", async ({ request }) => {
      expect((await request.formData()).get("file")).toMatchObject({
        name: "fixture.epub",
      });
      return HttpResponse.json({
        sha256: digest,
        title: "From the file",
        authors: ["Ada Example"],
        isbns: [],
        matches: [],
        suggested_id: null,
        exact_id: null,
        language: "",
      });
    }),
    http.post("/api/ebooks/files/import", async ({ request }) => {
      const body = await request.formData();
      expect(body.get("sha256")).toBe(digest);
      expect(body.get("book_id")).toBeNull();
      return HttpResponse.json({
        duplicate: false,
        book: { title: "From the file" },
      });
    }),
  );
  const user = userEvent.setup();
  renderLibrary();
  await user.click(screen.getByRole("link", { name: "Import EPUB files" }));
  await user.upload(
    screen.getByLabelText("Choose up to 12 EPUB files to review"),
    new File(["synthetic"], "fixture.epub", { type: "application/epub+zip" }),
  );
  expect(await screen.findByText("From the file")).toBeTruthy();
  await user.click(
    screen.getByRole("button", { name: "Import selected EPUBs" }),
  );
  expect(await screen.findByText("Imported")).toBeTruthy();
});

it("edits a book’s catalogue metadata and confirms recovery-copy removal", async () => {
  const book = {
    id: "local-abcdefabcdefabcdefabcdefab",
    title: "Glass Compass",
    authors: ["Ada Example"],
    edition: null,
    monitored: false,
    wanted: false,
    available: true,
    download: null,
    message: null,
  };
  let removed = false;
  server.use(
    http.get("/api/ebooks", () =>
      HttpResponse.json({ items: removed ? [] : [book], next_offset: null }),
    ),
    http.get("/api/ebooks/" + book.id, () => HttpResponse.json(book)),
    http.put("/api/ebooks/:id/metadata", async ({ request }) => {
      const changes = (await request.json()) as {
        title: string;
        authors: string[];
      };
      expect(changes.authors).toEqual(["Ada Example"]);
      book.title = changes.title;
      return HttpResponse.json(book);
    }),
    http.delete("/api/ebooks/:id", () => {
      removed = true;
      return HttpResponse.json({
        removed: true,
        archive: ".removed/fixture.epub",
      });
    }),
  );
  const user = userEvent.setup();
  renderLibrary();
  await user.click(await screen.findByRole("link", { name: "Glass Compass" }));
  await user.click(await screen.findByRole("button", { name: "Settings" }));
  await user.click(
    await screen.findByRole("button", { name: "Edit metadata" }),
  );
  const title = screen.getByRole("textbox", { name: "Title", exact: true });
  await user.clear(title);
  await user.type(title, "Revised compass");
  await user.click(screen.getByRole("button", { name: "Save metadata" }));
  expect(
    await screen.findByRole("heading", { name: "Revised compass" }),
  ).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Remove book" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog.textContent).toContain("recovery copy");
  const button = Array.from(dialog.querySelectorAll("button")).find(
    (item) => item.textContent === "Remove book",
  );
  if (!button) throw new Error("Missing remove confirmation");
  await user.click(button);
  expect(await screen.findByText("Ebook removed")).toBeTruthy();
});

it("filters and pages the library, then keeps the active filter in grid view", async () => {
  const requests: URLSearchParams[] = [];
  server.use(
    http.get("/api/ebooks", ({ request }) => {
      const params = new URL(request.url).searchParams;
      requests.push(params);
      const offset = Number(params.get("offset"));
      return HttpResponse.json({
        total: 22,
        items: [
          {
            id: "OL1W",
            title: "Book " + offset,
            authors: ["Ada"],
            monitored: true,
          },
        ],
        next_offset: offset ? null : 20,
      });
    }),
  );
  const user = userEvent.setup();
  renderLibrary();
  await user.type(
    screen.getByRole("searchbox", { name: "Filter ebooks" }),
    "all",
  );
  await waitFor(() => expect(requests.at(-1)?.get("q")).toBe("all"));
  await user.click(await screen.findByRole("button", { name: "Next page" }));
  expect(await screen.findByText("Book 20")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Grid view" }));
  expect(await screen.findByRole("heading", { name: "Book 0" })).toBeTruthy();
  expect(requests.at(-1)?.get("limit")).toBe("24");
  expect(requests.at(-1)?.get("q")).toBe("all");
  localStorage.removeItem("comicarr-library-view");
});

it("switches the main search to ebooks and opens an existing book in either view", async () => {
  server.use(
    http.get("/api/ebooks/search", ({ request }) => {
      expect(new URL(request.url).searchParams.get("q")).toBe("Compass");
      return HttpResponse.json([
        { id: "OL1W", title: "Compass", authors: ["Ada"], in_library: true },
      ]);
    }),
  );
  const user = userEvent.setup();
  render(<SearchPage />, { route: "/search?q=Compass", useMemoryRouter: true });
  await user.click(screen.getByRole("button", { name: "Ebooks" }));
  expect(
    (await screen.findByRole("link", { name: "Open Compass" })).getAttribute(
      "href",
    ),
  ).toBe("/ebooks/OL1W");
  await user.click(screen.getByRole("button", { name: "Grid view" }));
  expect(screen.getByRole("link", { name: "Open" }).getAttribute("href")).toBe(
    "/ebooks/OL1W",
  );
  localStorage.removeItem("comicarr-search-view");
});

it("pauses only the selected books and clears the selection after refresh", async () => {
  const items = ["One", "Two", "Three"].map((title, i) => ({
    id: "OL" + i + "W",
    title,
    authors: [],
    monitored: true,
  }));
  const changed: string[] = [];
  server.use(
    http.get("/api/ebooks", () =>
      HttpResponse.json({ total: items.length, items, next_offset: null }),
    ),
    http.patch("/api/ebooks/:id", async ({ params, request }) => {
      expect(await request.json()).toEqual({ monitored: false });
      const book = items.find((item) => item.id === params.id)!;
      changed.push(book.title);
      book.monitored = false;
      return HttpResponse.json(book);
    }),
  );
  const user = userEvent.setup();
  renderLibrary();
  await user.click(await screen.findByRole("checkbox", { name: "Select One" }));
  await user.click(screen.getByRole("checkbox", { name: "Select Three" }));
  await user.click(screen.getByRole("button", { name: "Pause" }));
  await waitFor(() =>
    expect(screen.queryByRole("button", { name: "Pause" })).toBeNull(),
  );
  expect(changed).toEqual(["One", "Three"]);
});

it("keeps the common heading and the draft while switching media types", async () => {
  server.use(
    http.get("/api/config", () =>
      HttpResponse.json({
        comicvine_enabled: true,
        comicvine_api_set: true,
        mangadex_enabled: true,
      }),
    ),
  );
  const user = userEvent.setup();
  render(<SearchPage />, { route: "/search", useMemoryRouter: true });
  await user.type(
    screen.getByRole("textbox", { name: "Search comics" }),
    "Foundation",
  );
  for (const [kind, field] of [
    ["Manga", "Search manga"],
    ["Ebooks", "Search ebooks"],
    ["Comics", "Search comics"],
  ]) {
    await user.click(await screen.findByRole("button", { name: kind }));
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Add to library",
    );
    expect(
      screen.getByRole<HTMLInputElement>("textbox", { name: field }).value,
    ).toBe("Foundation");
    expect(!!screen.queryByRole("textbox", { name: "Filter by author" })).toBe(
      kind === "Ebooks",
    );
  }
});
