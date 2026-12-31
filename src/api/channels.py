"""
Channel and program endpoints.
"""

import logging
from flask import Blueprint, jsonify, request
from dateutil.parser import isoparse

from . import ServiceRegistry
from ..utils.time_utils import now_utc, to_utc_isoformat

logger = logging.getLogger(__name__)

channels_bp = Blueprint("channels", __name__)


@channels_bp.route("/health", methods=["GET"])
def health_check():
    """Health check endpoint."""
    return jsonify({"status": "healthy", "timestamp": to_utc_isoformat(now_utc())})


@channels_bp.route("/channels", methods=["GET"])
def list_channels():
    """List all channels."""
    try:
        epg_service = ServiceRegistry.epg_service
        assert epg_service is not None, "EPG service not initialized"
        channels = epg_service.list_channels()
        return jsonify([channel.to_dict() for channel in channels])
    except Exception as e:
        logger.error(f"Error listing channels: {e}")
        return jsonify({"error": str(e)}), 500


@channels_bp.route("/channels/<channel_identifier>", methods=["GET"])
def get_channel(channel_identifier):
    """Get channel by ID, name, or alias."""
    try:
        epg_service = ServiceRegistry.epg_service
        assert epg_service is not None, "EPG service not initialized"
        channel = epg_service.get_channel_by_id_or_alias(channel_identifier)
        if not channel:
            return jsonify({"error": "Channel not found"}), 404

        return jsonify(channel.to_dict())
    except Exception as e:
        logger.error(f"Error getting channel {channel_identifier}: {e}")
        return jsonify({"error": str(e)}), 500


@channels_bp.route("/channels/<channel_identifier>/programs", methods=["GET"])
def get_channel_programs(channel_identifier):
    """
    Get programs for a channel within a time range.

    Query: start, end (ISO 8601, required); provider (optional provider name,
    used to resolve provider-native channel ids unambiguously).
    """
    try:
        epg_service = ServiceRegistry.epg_service
        assert epg_service is not None, "EPG service not initialized"

        # Parse query parameters
        start_str = request.args.get("start")
        end_str = request.args.get("end")

        if not start_str or not end_str:
            return (
                jsonify({"error": "Both start and end query parameters are required"}),
                400,
            )

        try:
            start = isoparse(start_str)
            end = isoparse(end_str)
        except ValueError as e:
            return jsonify({"error": f"Invalid datetime format: {e}"}), 400

        # Validate time range
        if start >= end:
            return jsonify({"error": "Start time must be before end time"}), 400

        # Resolve the channel. If the caller knows the provider (e.g. the UI's
        # provider filter, which holds provider-native Ultimate Backend ids),
        # resolve provider-scoped first: that is unambiguous and cannot be
        # shadowed by a logical channels.id that happens to equal the id.
        # Otherwise (or if that finds nothing) fall back to ID, name, alias.
        provider = request.args.get("provider")
        channel = None
        if provider:
            channel = epg_service.get_channel_by_provider_and_id(
                provider, channel_identifier
            )
        if not channel:
            channel = epg_service.get_channel_by_id_or_alias(channel_identifier)
        if not channel:
            return jsonify({"error": "Channel not found"}), 404

        # Get programs
        programs = epg_service.get_programs(channel.id, start, end)

        return jsonify([program.to_dict() for program in programs])

    except Exception as e:
        logger.error(f"Error getting programs for channel {channel_identifier}: {e}")
        return jsonify({"error": str(e)}), 500

MAX_BATCH_CHANNELS = 100


@channels_bp.route("/programs", methods=["GET"])
def get_programs_batch():
    """
    Programs of several channels for one time range.

    Query: channel (repeated, max 100), start, end (ISO 8601), provider (optional).
    Response: {"programs": {<identifier as requested>: [...]}}; an unknown
    channel gets an empty list.
    """
    try:
        epg_service = ServiceRegistry.epg_service
        assert epg_service is not None, "EPG service not initialized"

        identifiers = list(dict.fromkeys(c for c in request.args.getlist("channel") if c))
        if not identifiers or len(identifiers) > MAX_BATCH_CHANNELS:
            return jsonify({"error": f"1 to {MAX_BATCH_CHANNELS} channel parameters required"}), 400
        try:
            start = isoparse(request.args.get("start", ""))
            end = isoparse(request.args.get("end", ""))
        except ValueError as e:
            return jsonify({"error": f"Invalid datetime format: {e}"}), 400
        if start >= end:
            return jsonify({"error": "Start time must be before end time"}), 400

        provider = request.args.get("provider")
        result = {}
        for identifier in identifiers:
            channel = None
            if provider:
                channel = epg_service.get_channel_by_provider_and_id(provider, identifier)
            if not channel:
                channel = epg_service.get_channel_by_id_or_alias(identifier)
            programs = epg_service.get_programs(channel.id, start, end) if channel else []
            result[identifier] = [program.to_dict() for program in programs]
        return jsonify({"programs": result})

    except Exception as e:
        logger.error(f"Error getting programs batch: {e}")
        return jsonify({"error": "internal error"}), 500
