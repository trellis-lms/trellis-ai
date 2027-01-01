"""What each kind means, as the model is shown it. The margin depends on this wording."""

from collections.abc import Mapping
from typing import Final

from trellis_embedding.video_public_sort.model import VideoKind

KIND_DESCRIPTIONS: Final[Mapping[VideoKind, str]] = {
    VideoKind.TALK: "A talk or speech: one speaker presents an idea or a story to an audience, such as a conference or TED talk",
    VideoKind.INTERVIEW: "An interview or conversation: two or more people ask and answer questions, a podcast dialogue or a street interview",
    VideoKind.NEWS: "A news report: a journalist reports and explains current events",
    VideoKind.VLOG: "A vlog: someone films their own day, home or trip and talks to the camera about what they are doing",
    VideoKind.LESSON: "A language lesson: a teacher teaches words, grammar, pronunciation or listening to learners",
    VideoKind.STORY: "A story or animated film: a narrated tale or characters acting out fiction",
    VideoKind.SONG: "A song or music video: sung lyrics with verses and a chorus",
}
