# PROJ-20: Profile avatar upload

## Acceptance Criteria
- AC1: The profile screen displays a circular avatar with a camera icon overlay.
- AC2: Tapping the avatar opens the device image picker; selecting an image updates the avatar immediately (optimistic update).
- AC3: Upload failure reverts the avatar to the previous image and shows an error snackbar.
- AC4: Avatar URL is persisted in the user profile API (`PATCH /profiles/{id}`) on success.
