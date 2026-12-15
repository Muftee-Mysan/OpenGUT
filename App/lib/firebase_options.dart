import 'package:firebase_core/firebase_core.dart' show FirebaseOptions;

/// The study's Firebase project (open-gut, set up by Lithira Budvin for
/// App-Study). Firebase client settings are not secret: access is controlled
/// by the sign-in and the Firestore rules in App/firebase/firestore.rules.
///
/// The appId is this app's own registration (org.opengut.opengut_app) in the
/// project. To use another project, replace these values with the ones the
/// Firebase console shows for its Android app.
class StudyFirebase {
  static const FirebaseOptions android = FirebaseOptions(
    apiKey: 'AIzaSyAPQa98rsEJLA9qSFn1uI6SgFJdKsFjs0E',
    appId: '1:386847348572:android:3623b4bbe0361c93b4d399',
    messagingSenderId: '386847348572',
    projectId: 'open-gut',
    storageBucket: 'open-gut.firebasestorage.app',
  );
}
