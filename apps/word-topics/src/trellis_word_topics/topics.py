"""What each topic means, as the model is shown it. The threshold depends on this wording."""

from collections.abc import Mapping
from typing import Final

from trellis_sdk.generated.models.common import Topic

TOPIC_DESCRIPTIONS: Final[Mapping[Topic, str]] = {
    Topic.FEELINGS: "Feelings and emotions: moods and emotional states",
    Topic.CHARACTER: "Personality and character: what someone is like: brave, honest, careless",
    Topic.PEOPLE: "Family and people: relatives, friends and relationships",
    Topic.HOME: "House and home: rooms, furniture and parts of a house",
    Topic.FOOD: "Food and drink: ingredients, dishes, meals and cooking",
    Topic.CLOTHES: "Clothes and fashion: things people wear",
    Topic.HEALTH: "Health and body: illness, medicine, doctors and the human body",
    Topic.SCHOOL: "School and education: lessons, students, teachers and exams",
    Topic.WORK: "Work and business: jobs, offices, companies and careers",
    Topic.MONEY: "Money and shopping: prices, payments, banking and buying things",
    Topic.TRAVEL: "Travel and transport: trips, tickets, vehicles, hotels and sightseeing",
    Topic.NATURE: "Nature and weather: landscapes, plants, seasons and the weather",
    Topic.ANIMALS: "Animals: pets, wild animals, birds and fish",
    Topic.ARTS: "Arts and entertainment: music, films, books, painting and theatre",
    Topic.SPORTS: "Sports: games, players, teams and competitions",
    Topic.TECHNOLOGY: "Technology and internet: computers, phones, devices and software",
    Topic.LAW: "Law and crime: police, courts, criminals and justice",
    Topic.CULTURE: "Culture and history: traditions, religion, legends and the past",
}
