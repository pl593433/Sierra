import unittest
from unittest.mock import patch

from core.offline_agent import OfflineAgent
from core.offline_emotion import KNOWLEDGE_DIR, recognize, supportive_reply


class OfflineEmotionTests(unittest.TestCase):
    def test_mixed_emotions(self):
        text = "I'm excited but nervous about my first day."
        self.assertEqual(set(recognize(text)), {"excitement", "nervousness"})
        self.assertIn("Two feelings", OfflineAgent().execute_text_command(text))

    def test_hindi_and_hinglish_transcripts(self):
        for text in ("मैं बहुत उदास हूँ", "Mujhe bahut udaas feel ho raha hai"):
            with self.subTest(text=text):
                self.assertEqual(recognize(text), ("sadness",))
                self.assertIn("mushkil", OfflineAgent().execute_text_command(text))
        self.assertEqual(recognize("मुझे बहुत नर्वस फील हो रहा है"), ("nervousness",))

    def test_no_emotion_claim_for_negation_fact_or_third_party(self):
        for text in ("I am not sad.", "I am writing notes for class.", "My friend is sad."):
            with self.subTest(text=text):
                self.assertIsNone(supportive_reply(text))

    def test_existing_command_runs_without_emotion_analysis(self):
        agent = OfflineAgent()
        with patch.object(agent, "_volume_up", return_value="Volume increased.") as volume:
            with patch("core.offline_agent.supportive_reply", side_effect=AssertionError):
                self.assertEqual(agent.execute_text_command("volume up"), "Sir, Volume increased.")
        volume.assert_called_once_with()

    def test_unclear_disclosure_invites_follow_up(self):
        self.assertEqual(supportive_reply("I feel meh."), "I'm listening. Would you like to tell me more?")

    def test_disclosure_and_music_request_share_a_reply(self):
        agent = OfflineAgent()
        for text in (
            "I feel sad, please play music.",
            "Aaj bahut down feel kar raha hoon, thoda music chala do.",
            "मैं आज उदास हूँ और गाना चला दो।",
        ):
            with self.subTest(text=text), patch.object(agent, "_media_play_pause", return_value="Play/Pause toggled.") as media:
                reply = agent.execute_text_command(text)
                self.assertIn("Play/Pause toggled.", reply)
                self.assertTrue("sorry" in reply or "difficult" in reply or "mushkil" in reply)
                self.assertNotIn("tell me more", reply)
                media.assert_called_once_with()

    def test_local_hindi_selection_requires_stronger_evidence(self):
        from core.offline_listener import OfflineSpeechRecognizer

        listener = OfflineSpeechRecognizer()
        with (patch.object(listener, "get_model", return_value="en"),
              patch.object(listener, "_hindi_path") as path,
              patch.object(OfflineSpeechRecognizer, "_hindi_model", "hi"),
              patch.object(listener, "_decode") as decode):
            path.is_dir.return_value = True
            decode.side_effect = [("i am the", 0.53), ("मैं उदास हूँ", 0.84)]
            self.assertEqual(listener.transcribe_local([b"pcm"]), "मैं उदास हूँ")
            decode.side_effect = [("i feel sad", 0.87), ("मैं उदास हूँ", 0.89)]
            self.assertEqual(listener.transcribe_local([b"pcm"]), "i feel sad")

    @unittest.skipUnless((KNOWLEDGE_DIR / "GoEmotions" / "train.tsv").is_file(), "Local GoEmotions data")
    def test_training_based_inference(self):
        labels = recognize("I feel like everything fell apart")
        self.assertIn("sadness", labels)

    @unittest.skipUnless((KNOWLEDGE_DIR / "EmpatheticDialogues" / "replies.json").is_file(), "Local sample")
    def test_curated_dialogue_openings(self):
        self.assertTrue(supportive_reply("I feel sad.").startswith("I'm sorry to hear that."))
        self.assertTrue(supportive_reply("I feel happy.").startswith("That's wonderful!"))
