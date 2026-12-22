/** Filename routing only, after the caller verifies the exact manifest and review.
 * This is not approval: the protected gate independently enforces provenance.
 */
const SCOPE_FRAME = 'sequence-media-library-003.png';
export const MEDIA_003_OLD_SHA = 'f41ab4b26180e4779da41e8b9222c8e166d95641942d5c808e1985fb7c6e2545';
export const MEDIA_003_NEW_SHA = '78bc1e4fa7986e5957511b686e69a5f6026a33cbae1fe6d98fdf7a8d83580191';

type SnapshotBinding = {
  state: string;
  project: string;
  environmentHash: string;
};

export function exactMediaSnapshotName(
  name: string,
  binding: SnapshotBinding,
  reviewSha: string,
  exactManifest: boolean,
  readDefaultSha: () => string
): string {
  if (
    !exactManifest ||
    name !== SCOPE_FRAME ||
    binding.state !== 'media-library' ||
    binding.project !== 'chromium-landscape-touch'
  ) return name;
  if (reviewSha === MEDIA_003_OLD_SHA) return name;
  if (
    reviewSha !== MEDIA_003_NEW_SHA ||
    !/^[0-9a-f]{64}$/.test(binding.environmentHash) ||
    readDefaultSha() !== MEDIA_003_OLD_SHA
  ) throw new Error('unapproved exact Media frame override');
  return `sequence-media-library-003-env-${binding.environmentHash}.png`;
}
