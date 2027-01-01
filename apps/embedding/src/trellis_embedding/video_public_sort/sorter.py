"""Every group of one video."""

from trellis_embedding.video_public_sort.classifier import VideoClassifier
from trellis_embedding.video_public_sort.language import LanguageDetector
from trellis_embedding.video_public_sort.level import LevelEstimator
from trellis_embedding.video_public_sort.model import SortedVideo, VideoToSort


class VideoSorter:
    def __init__(
        self,
        classifier: VideoClassifier,
        levels: LevelEstimator,
        languages: LanguageDetector,
    ) -> None:
        self._classifier = classifier
        self._levels = levels
        self._languages = languages

    @property
    def margins(self) -> tuple[float, float]:
        """The topic's and the kind's: what a sure answer needed."""
        return self._classifier.topic_margin, self._classifier.kind_margin

    def sort(self, video: VideoToSort) -> SortedVideo:
        return SortedVideo(
            classification=self._classifier.classify(video),
            level=self._levels.estimate(video),
            # An uploaded track can be a translation, so its language says nothing about the speech.
            # Neither availability source reports the audio's language.
            spoken_language=None if video.manual_captions else self._languages.detect(video.text),
        )
