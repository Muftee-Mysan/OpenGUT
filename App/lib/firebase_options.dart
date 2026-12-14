import 'package:firebase_core/firebase_core.dart' show FirebaseOptions;

/// The study's Firebase project (open-gut, set up by Lithira Budvin for
/// App-Study). Firebase client settings are not secret: access is controlled
/// by the sign-in and the Firestore rules in App/firebase/firestore.rules.
///
/// To use another project, or once this app's package name
/// (org.opengut.opengut_app) is added to the project, replace these values
/// with the ones the Firebase console shows for the Android app.
class StudyFirebase {
  static const FirebaseOptions android = FirebaseOptions(
    apiKey: 'AIzaSyAPQa98rsEJLA9qSFn1uI6SgFJdKsFjs0E',
    appId: '1:386847348572:android:66c2c27210bce76ab4d399',
    messagingSenderId: '386847348572',
    projectId: 'open-gut',
    storageBucket: 'open-gut.firebasestorage.app',
  );
}
