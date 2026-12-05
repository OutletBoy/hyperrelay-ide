"""
Phase 38: Music Engine - Google Lyria Integration
High-fidelity music generation using Google's Lyria model.
"""

import asyncio
import wave
import struct
import os
from typing import Optional

try:
    from google import genai
    from google.genai.types import LiveMusicGenerationConfig
    LYRIA_AVAILABLE = True
except ImportError:
    LYRIA_AVAILABLE = False
    print("⚠️ [Music Engine] google-genai not installed. Music generation disabled.")


class MusicEngine:
    """Synchronous wrapper for Google Lyria WebSocket API"""
    
    def __init__(self, api_key: str):
        self.api_key = api_key
        self.model_name = "models/lyria-realtime-exp"
        
        if not LYRIA_AVAILABLE:
            raise ImportError("google-genai library not installed. Run: pip install google-genai soundfile numpy")
    
    async def _generate_track_async(self, prompt: str, output_path: str, bpm: int, duration: int):
        """Async method to handle WebSocket communication with Lyria"""
        print(f"🎵 [Music Engine] Generating track: '{prompt}' ({bpm} BPM, {duration}s)")
        
        # Configure client with v1alpha API (required for Lyria RealTime)
        client = genai.Client(
            api_key=self.api_key,
            http_options={'api_version': 'v1alpha'}
        )
        
        # Configure music generation
        # Only use supported parameters (audio_format and response_modalities not supported in SDK)
        config = LiveMusicGenerationConfig(
            bpm=bpm,
            temperature=1.0  # Standard creativity setting
        )
        
        # Collect audio chunks
        audio_chunks = []
        sample_rate = 48000  # Lyria RealTime outputs 48kHz stereo PCM16
        
        try:
            # Start Lyria RealTime music session
            async with client.aio.live.music.connect(model=self.model_name) as session:
                print(f"🎼 [Music Engine] Connected to Lyria RealTime")
                
                # Set music generation prompt with weighted prompts
                await session.set_weighted_prompts(
                    prompts=[{"text": prompt, "weight": 1.0}]
                )
                print(f"  📝 Set prompt: {prompt[:50]}...")
                
                # Configure BPM and temperature
                await session.set_music_generation_config(config=config)
                print(f"  ⚙️ Configured: {bpm} BPM, temp=1.0")
                
                # Start playback
                await session.play()
                print(f"  ▶️ Started generation (target: {duration}s)")
                
                # Collect audio chunks for specified duration
                import time
                start_time = time.time()
                chunk_count = 0
                
                async for message in session.receive():
                    # Check if we've collected enough audio
                    if time.time() - start_time > duration:
                        await session.stop()
                        break
                    
                    # Extract audio chunks from server messages
                    if message.server_content and hasattr(message.server_content, 'audio_chunks'):
                        for chunk in message.server_content.audio_chunks:
                            if hasattr(chunk, 'data') and chunk.data:
                                # Decode base64 audio data to raw bytes
                                import base64
                                audio_bytes = base64.b64decode(chunk.data) if isinstance(chunk.data, str) else chunk.data
                                audio_chunks.append(audio_bytes)
                                chunk_count += 1
                                if chunk_count % 10 == 0:
                                    print(f"  📦 Received {chunk_count} chunks ({len(audio_bytes)} bytes)")
                
                print(f"✅ [Music Engine] Received {len(audio_chunks)} audio chunks total")
                
        except Exception as e:
            print(f"❌ [Music Engine] WebSocket error: {e}")
            raise
        
        # Combine all chunks into single bytes object
        if not audio_chunks:
            raise ValueError("No audio data received from Lyria")
        
        combined_audio = b''.join(audio_chunks)
        print(f"🎵 [Music Engine] Combined audio: {len(combined_audio)} bytes")
        
        # Save as WAV file
        self._save_as_wav(combined_audio, output_path, sample_rate)
        print(f"💾 [Music Engine] Saved to: {output_path}")
        
        return output_path
    
    def _save_as_wav(self, pcm_data: bytes, output_path: str, sample_rate: int):
        """Convert raw PCM16 data to WAV file"""
        # Ensure output directory exists
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        
        # PCM16 = 16-bit signed integers, 2 channels (stereo)
        num_channels = 2  # Lyria RealTime outputs stereo
        sample_width = 2  # 16-bit = 2 bytes
        
        # Write WAV file
        with wave.open(output_path, 'wb') as wav_file:
            wav_file.setnchannels(num_channels)
            wav_file.setsampwidth(sample_width)
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(pcm_data)
        
        # Verify file was created
        if not os.path.exists(output_path):
            raise IOError(f"Failed to create WAV file: {output_path}")
        
        file_size = os.path.getsize(output_path)
        duration_calc = len(pcm_data) / (sample_rate * num_channels * sample_width)
        print(f"  📊 WAV Stats: {file_size} bytes, ~{duration_calc:.1f}s")
    
    def generate_track(self, prompt: str, output_path: str, bpm: int = 120, duration: int = 10) -> str:
        """
        Synchronous wrapper for music generation.
        
        Args:
            prompt: Description of the music to generate
            output_path: Where to save the WAV file
            bpm: Beats per minute (default: 120)
            duration: Duration in seconds (default: 10)
        
        Returns:
            Path to the generated WAV file
        """
        try:
            # Run async method in sync context
            return asyncio.run(self._generate_track_async(prompt, output_path, bpm, duration))
        except Exception as e:
            print(f"❌ [Music Engine] Generation failed: {e}")
            raise


# Singleton instance (will be initialized in server.py with API key)
_music_engine_instance: Optional[MusicEngine] = None


def initialize_music_engine(api_key: str):
    """Initialize the global music engine instance"""
    global _music_engine_instance
    if not LYRIA_AVAILABLE:
        print("⚠️ [Music Engine] Skipping initialization - library not available")
        return False
    
    try:
        _music_engine_instance = MusicEngine(api_key)
        print("✅ [Music Engine] Initialized successfully")
        return True
    except Exception as e:
        print(f"❌ [Music Engine] Initialization failed: {e}")
        return False


def get_music_engine() -> Optional[MusicEngine]:
    """Get the global music engine instance"""
    return _music_engine_instance


def is_music_available() -> bool:
    """Check if music generation is available"""
    return LYRIA_AVAILABLE and _music_engine_instance is not None
