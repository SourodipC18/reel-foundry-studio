export function exportActivity(progress: number, label: string) {
  if (progress >= 98) return "Saving " + label;
  if (progress >= 96) return "Checking " + label;
  if (progress >= 10) return "Rendering " + label + " · " + progress + "%";
  if (progress >= 5) return "Preparing shot layouts for " + label;
  return "Loading footage for " + label;
}
