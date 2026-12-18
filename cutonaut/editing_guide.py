"""Retrieve a single packaged editing topic on demand."""
from importlib.resources import files

TOPICS = {
    "story": ("Story and pace", "Повествование и темп"),
    "picture": ("Attention, motion and layers", "Внимание, движение и слои"),
    "text": ("Titles and subtitles", "Титры и субтитры"),
    "sound": ("Voice, music and silence", "Голос, музыка и тишина"),
    "review": ("Investigate and compare", "Исследование и сравнение"),
}
LANGUAGES = ("en", "ru")


def editing_guide(topic, language):
    if topic is None:
        return {"topics": [{"id": key, "title": titles[LANGUAGES.index(language)]}
                           for key, titles in TOPICS.items()]}
    resource = files("cutonaut").joinpath("guide_topics", f"{topic}.{language}.md")
    return {"topic": topic, "language": language, "guide": resource.read_text(encoding="utf-8")}
