"""LLM symptom routing endpoint: JSON validation, citations, emergency, fallback."""

from __future__ import annotations

import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from assistant.tests.factories import make_clinic, make_doctor, make_speciality
from patients.models import SymptomCheck
from patients.services.mr_number import create_patient

User = get_user_model()


def _llm_payload(**overrides):
    payload = {
        "is_emergency": False,
        "message": "Your symptoms are evaluated by a dermatologist.",
        "emergency_advice": None,
        "recommendations": [
            {
                "specialty": "Dermatologist",
                "reason": "Skin rashes and itching are evaluated by a dermatologist.",
                "citation": {
                    "source": "Mayo Clinic",
                    "title": "Dermatology - Overview",
                    "url": "https://www.mayoclinic.org/departments-centers/dermatology",
                },
            }
        ],
    }
    payload.update(overrides)
    return payload


class SymptomCheckLlmTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.clinic = make_clinic(name="AI Symptom Clinic")
        self.derm = make_speciality("Dermatology")
        self.cardio = make_speciality("Cardiology")
        self.derm_doc = make_doctor(
            username="ai_derm_doc",
            first_name="Skin",
            last_name="Doc",
            clinic=self.clinic,
            specialities=[self.derm],
        )
        self.cardio_doc = make_doctor(
            username="ai_cardio_doc",
            first_name="Heart",
            last_name="Doc",
            clinic=self.clinic,
            specialities=[self.cardio],
        )
        self.user = User.objects.create_user(
            username="ai_symptom_patient",
            email="ai_symptom_patient@example.com",
            password="pass12345",
            role=User.Role.PATIENT,
        )
        self.patient = create_patient(
            phone="03061112444",
            name="AI Symptom Patient",
            user=self.user,
        )
        self.client.force_authenticate(user=self.user)

    def _post(self, symptoms="I have an itchy skin rash on my arm"):
        return self.client.post(
            "/api/patient/symptoms/ai-check/",
            {"symptoms": symptoms},
            format="json",
        )

    @patch("patients.services.symptom_llm.call_symptom_llm")
    def test_valid_llm_response_maps_speciality_and_doctors(self, mock_call):
        mock_call.return_value = _llm_payload()

        res = self._post()

        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        self.assertEqual(res.data["engine"], "llm")
        self.assertFalse(res.data["is_emergency"])
        self.assertEqual(len(res.data["recommendations"]), 1)
        rec = res.data["recommendations"][0]
        self.assertEqual(rec["specialty"], "Dermatologist")
        self.assertEqual(rec["speciality"]["name"], "Dermatology")
        self.assertEqual(rec["citation"]["source"], "NHS")
        self.assertEqual(
            rec["citation"]["url"],
            "https://www.nhs.uk/conditions/itchy-skin/",
        )
        doctor_ids = {d["id"] for d in rec["doctors"]}
        self.assertIn(self.derm_doc.id, doctor_ids)
        self.assertNotIn(self.cardio_doc.id, doctor_ids)
        self.assertIn(self.derm_doc.id, {d["id"] for d in res.data["recommended_doctors"]})
        self.assertEqual(
            [s["name"] for s in res.data["recommended_specialities"]],
            ["Dermatology"],
        )
        self.assertIn("disclaimer", res.data)

        check = SymptomCheck.objects.get(pk=res.data["id"])
        self.assertEqual(check.summary, "Your symptoms are evaluated by a dermatologist.")
        self.assertEqual(check.urgency, SymptomCheck.Urgency.ROUTINE)
        self.assertEqual(list(check.recommended_specialities.all()), [self.derm])

    @patch("patients.services.symptom_llm.call_symptom_llm")
    def test_llm_emergency_returns_no_routine_specialities(self, mock_call):
        mock_call.return_value = _llm_payload(
            is_emergency=True,
            message="Go to the emergency department now.",
            emergency_advice="Call 1122.",
        )

        res = self._post("I have severe chest pain and cannot breathe")

        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        self.assertTrue(res.data["is_emergency"])
        self.assertEqual(res.data["recommendations"], [])
        self.assertEqual(res.data["recommended_doctors"], [])
        self.assertIn("Rescue 1122", res.data["emergency_advice"])
        self.assertIn("Rescue 1122", res.data["message"])

        check = SymptomCheck.objects.get(pk=res.data["id"])
        self.assertEqual(check.urgency, SymptomCheck.Urgency.EMERGENCY)
        self.assertEqual(check.recommended_specialities.count(), 0)

    @patch("patients.services.symptom_llm.call_symptom_llm")
    def test_server_side_emergency_keyword_overrides_llm(self, mock_call):
        mock_call.return_value = _llm_payload(is_emergency=False)

        res = self._post("My father had a seizure and is unconscious")

        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        self.assertTrue(res.data["is_emergency"])
        self.assertEqual(res.data["recommendations"], [])
        self.assertIn("Rescue 1122", res.data["emergency_advice"])

    @patch("patients.services.symptom_llm.call_symptom_llm")
    def test_llm_url_is_replaced_with_curated_verified_citation(self, mock_call):
        payload = _llm_payload()
        payload["recommendations"][0]["citation"] = {
            "source": "Mayo Clinic",
            "title": "Fake page",
            "url": "https://evil.example/dermatology",
        }
        mock_call.return_value = payload

        res = self._post()

        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        citation = res.data["recommendations"][0]["citation"]
        self.assertEqual(citation["source"], "NHS")
        self.assertEqual(
            citation["url"],
            "https://www.nhs.uk/conditions/itchy-skin/",
        )
        self.assertNotIn("evil.example", citation["url"])

    @patch("patients.services.symptom_llm.call_symptom_llm")
    def test_unknown_speciality_gets_plain_source_without_url(self, mock_call):
        payload = _llm_payload(
            recommendations=[
                {
                    "specialty": "Podiatrist",
                    "reason": "Foot and ankle conditions are evaluated by a podiatrist.",
                    "citation": {
                        "source": "Mayo Clinic",
                        "title": "Podiatry",
                        "url": "https://www.mayoclinic.org/departments-centers/podiatry",
                    },
                }
            ]
        )
        mock_call.return_value = payload

        res = self._post("Pain in my big toe for two days")

        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        self.assertEqual(res.data["engine"], "llm")
        rec = res.data["recommendations"][0]
        self.assertIsNone(rec["speciality"])
        self.assertEqual(rec["citation"]["source"], "Mayo Clinic")
        self.assertEqual(rec["citation"]["url"], "")

    @patch("patients.services.symptom_llm.call_symptom_llm")
    def test_unknown_source_and_bad_url_drops_recommendation_and_falls_back(
        self, mock_call
    ):
        payload = _llm_payload(
            recommendations=[
                {
                    "specialty": "Dermatologist",
                    "reason": "Skin issues.",
                    "citation": {
                        "source": "Some Blog",
                        "title": "x",
                        "url": "https://evil.example/x",
                    },
                }
            ]
        )
        mock_call.return_value = payload

        res = self._post("I have a bad skin rash and itch")

        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        self.assertEqual(res.data["engine"], "rules")
        rec = res.data["recommendations"][0]
        self.assertIsNone(rec["citation"])
        self.assertEqual(rec["speciality"]["name"], "Dermatology")

    @patch("patients.services.symptom_llm.call_symptom_llm")
    def test_llm_failure_falls_back_to_rules(self, mock_call):
        mock_call.return_value = None

        res = self._post("I have a bad skin rash and itch")

        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        self.assertEqual(res.data["engine"], "rules")
        spec_names = {s["name"] for s in res.data["recommended_specialities"]}
        self.assertIn("Dermatology", spec_names)
        self.assertIn(self.derm_doc.id, {d["id"] for d in res.data["recommended_doctors"]})

    def test_empty_symptoms_rejected(self):
        res = self._post("   ")

        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("patients.services.symptom_llm.call_symptom_llm")
    def test_short_capsule_symptom_accepted(self, mock_call):
        mock_call.return_value = _llm_payload()
        res = self._post("Fever")

        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        self.assertEqual(res.data["engine"], "llm")

    def test_rule_endpoint_accepts_short_capsule_symptom(self):
        res = self.client.post(
            "/api/patient/symptoms/check/",
            {"symptoms": "Fever"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)

    def test_requires_authentication(self):
        self.client.force_authenticate(user=None)

        res = self._post()

        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)


class SymptomLlmParsingTests(TestCase):
    def test_extract_json_handles_code_fence(self):
        from patients.services.symptom_llm import _extract_json

        raw = "```json\n" + json.dumps({"is_emergency": False}) + "\n```"
        self.assertEqual(_extract_json(raw), {"is_emergency": False})

    def test_extract_json_handles_surrounding_text(self):
        from patients.services.symptom_llm import _extract_json

        raw = 'Sure! {"is_emergency": true} done'
        self.assertEqual(_extract_json(raw), {"is_emergency": True})

    def test_match_speciality_variants(self):
        from patients.services.symptom_llm import _match_speciality

        specs = [
            _spec("Dermatology"),
            _spec("Cardiology"),
            _spec("ENT Specialist"),
            _spec("Gynecology"),
            _spec("General Physician"),
        ]
        self.assertEqual(_match_speciality("Dermatologist", specs).name, "Dermatology")
        self.assertEqual(_match_speciality("Cardiologist", specs).name, "Cardiology")
        self.assertEqual(_match_speciality("ENT Specialist", specs).name, "ENT Specialist")
        self.assertEqual(_match_speciality("Gynecologist", specs).name, "Gynecology")
        self.assertEqual(_match_speciality("General Physician", specs).name, "General Physician")


def _spec(name):
    from catalog.models import Speciality

    return Speciality(name=name, is_active=True)
