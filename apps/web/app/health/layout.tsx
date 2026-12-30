// /health sits in the public site's frame (K-321, decision 0394): the public header, search, the
// keyboard shortcuts, and the site footer (decision 0205). It stays outside app/(public) only so its
// own folder keeps its tests and tables together.
export { default } from "../(public)/layout";
