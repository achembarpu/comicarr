export const LIBRARY_VIEW_KEY = "comicarr-library-view";
export function libraryGrid(view?: string | null) {
  if (view === "grid" || view === "list") return view === "grid";
  try {
    return localStorage.getItem(LIBRARY_VIEW_KEY) === "grid";
  } catch {
    return false;
  }
}
