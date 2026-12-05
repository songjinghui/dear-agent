export function sensitivityReviewFingerprint(content: string, sensitivity: string): string {
  return JSON.stringify([content, sensitivity]);
}

export function isSensitivityReviewCurrent(
  reviewedFingerprint: string | null,
  currentFingerprint: string,
): boolean {
  return reviewedFingerprint !== null && reviewedFingerprint === currentFingerprint;
}

export function invalidateSensitivityReview(): null {
  return null;
}
