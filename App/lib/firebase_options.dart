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

  /// The browser version (open-gut.web.app): the project's web app, the one
  /// App-Study's web build used.
  static const FirebaseOptions web = FirebaseOptions(
    apiKey: 'AIzaSyAQbR8KnbLPM5Q_h3KMa8VFAKYP28xMfGA',
    appId: '1:386847348572:web:7bb94f311178fa6db4d399',
    messagingSenderId: '386847348572',
    projectId: 'open-gut',
    authDomain: 'open-gut.firebaseapp.com',
    storageBucket: 'open-gut.firebasestorage.app',
  );
}
