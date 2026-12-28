import userEvent from "@testing-library/user-event";
import { Routes, Route, useLocation } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { SidebarProvider } from "@/components/ui/sidebar";
import AppSidebar from "@/components/layout/AppSidebar";
import { renderMinimal, screen } from "../test-utils";

vi.mock("@/hooks/useLibraryChat", () => ({
  useChatThreads: () => {
    throw new Error("sidebar must not load chat threads");
  },
}));

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({
    user: { username: "tester" },
    logout: vi.fn(),
  }),
}));

vi.mock("@/contexts/ThemeContext", () => ({
  useTheme: () => ({
    theme: "dark",
    preference: "dark",
    setPreference: vi.fn(),
    toggleTheme: vi.fn(),
  }),
}));

vi.mock("@/components/ui/toast", async () => {
  const actual = await vi.importActual<typeof import("@/components/ui/toast")>(
    "@/components/ui/toast",
  );
  return { ...actual, useToast: () => ({ addToast: vi.fn() }) };
});

describe("AppSidebar", () => {
  it("does not fetch chat threads just to render the chat launcher", () => {
    renderMinimal(
      <SidebarProvider>
        <AppSidebar />
      </SidebarProvider>,
      { useMemoryRouter: true },
    );

    expect(screen.getByText("ask about your library")).toBeTruthy();
  });

  it("names the collapsed Search control", () => {
    renderMinimal(
      <SidebarProvider defaultOpen={false}>
        <AppSidebar />
      </SidebarProvider>,
      { useMemoryRouter: true },
    );

    expect(
      screen.getByRole("button", { name: "Search", hidden: true }),
    ).toBeTruthy();
  });
});

it("sends a title to ebook search from the global search bar", async () => {
  const user = userEvent.setup();
  renderMinimal(
    <SidebarProvider>
      <AppSidebar />
      <Routes>
        <Route path="/search" element={<SearchLocation />} />
        <Route path="*" element={null} />
      </Routes>
    </SidebarProvider>,
    { useMemoryRouter: true },
  );
  await user.type(
    screen.getByLabelText("Search", { selector: "input" }),
    "Glass & Stone",
  );
  await user.click(screen.getByRole("button", { name: "Search ebooks" }));
  expect(screen.getByTestId("search-location").textContent).toBe(
    "?type=ebook&q=Glass%20%26%20Stone",
  );
});
function SearchLocation() {
  const location = useLocation();
  return <div data-testid="search-location">{location.search}</div>;
}
