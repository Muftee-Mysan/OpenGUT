# Study database (Firebase)

The app's optional **Study** page keeps its accounts and recording logs in a Firebase project: Authentication (email and password) and Cloud Firestore. Audio never goes to Firebase; it stays on the board's SD card and the phone. The study screens are Lithira Budvin's (App-Study).

| File | What it is |
|---|---|
| `firestore.rules` | Who may read and write what. Deploy these before people use the study. |
| `rules_test.mjs` | 58 checks of the rules in the Firestore emulator: every read and write the app makes, what a participant or an outsider must not do, and read-only access to App-Study's firmware releases |
| `firebase.json`, `package.json` | Settings for the test and the deploy |
| `../lib/firebase_options.dart` | The project the app connects to |

## What is stored

```
users/{uid}                              { orgId }: which study this account is in
joinCodes/{code}                         { orgId }: the 6-letter code participants join with
organizations/{orgId}                    the study: name, owner, join code, form options
organizations/{orgId}/members/{uid}      role (owner, admin, participant), participant ID
  └ private/profile                      name and email
organizations/{orgId}/sessions/{id}      one per recording: participant ID, board name, start,
                                         end, position, meal, feelings, notes, changes and
                                         comments during the recording, SD file name, and the
                                         board's bowel-sound analysis once it has been run
```

What the rules allow:
- **Participants** see only their own member entry, profile and sessions. They can add sessions only as themselves.
- **The owner and admins** see all members, profiles and sessions. They can rename participant IDs, edit the form options, remove members and delete session logs.
- **Only the owner** can make a member an admin. Nobody can take over a study or change its join code.
- **Joining** needs the study's code. People who are not members see nothing.

## Test the rules

This needs Node.js and Java. It runs on your PC only and never touches the real project.

```
cd App/firebase
npm install
npm test
```

It ends with `all passed`. On Windows the emulator sometimes keeps running afterwards. If the next run says "port taken", end the `java` process that runs `cloud-firestore-emulator`.

## Deploy the rules

This needs owner or editor access to the Firebase project.

```
npx firebase login
npm run deploy        # firebase deploy --only firestore:rules --project open-gut
```

Or paste `firestore.rules` into *Firebase console → Firestore Database → Rules* and publish.

## Publish the browser version

The browser version of the app (see the [App README](../README.md)) is served by Firebase Hosting at https://open-gut.web.app. This needs owner or editor access to the project.

```
cd App
flutter build web --release
cd firebase
npx firebase login
npm install           # once
npm run deploy:web    # copies ../build/web to public/, then firebase deploy --only hosting --project open-gut
```

Firebase only publishes a folder inside this one, hence the copy (`public/` is not committed). `deploy:web` touches only the website, never the Firestore rules.

## Project setup (once)

The app uses the `open-gut` project. For a new project, or to register this app, follow these steps in the Firebase console:
1. **Authentication → Sign-in method:** enable *Email/Password*.
2. **Firestore Database:** create it (production mode), then deploy the rules above.
3. **Project settings → Add app → Android:** package name `org.opengut.opengut_app`. Copy the app's *App ID* and *API key* into `App/lib/firebase_options.dart`. No `google-services.json` is needed: the app passes these values itself.
