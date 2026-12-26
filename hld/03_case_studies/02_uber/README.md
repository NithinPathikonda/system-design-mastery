# System Design: Design Ride-Sharing Platform (Uber / Lyft)

## 1. Scale & Back-of-the-Envelope
- **Traffic / Volume**: *1M active drivers* sending location every 4 seconds; a match offered within a few seconds.

## 2. SDE-III Deep-Dive & Architecture Focus
Geospatial indexing: Uber H3 (Hexagonal hierarchical) vs Google S2 vs QuadTree. Decoupling location ingestion via Kafka. Nearby-cell search and an atomic driver claim to prevent double booking.

## 3. 45-Minute Interview Progression
Follow `templates/hld_framework.md`:
1. Scope & Requirements (Functional & Non-Functional)
2. Capacity & Estimation
3. API Contracts & Database Schema
4. High-Level Component Architecture
5. Deep Dives, Bottlenecks, and Fault Tolerance
